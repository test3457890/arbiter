"""Build cloud-init seed ISOs for the T16 owner pilot, stage 1 (GNS3 VMs).

Run from the arbiter-gns3-lab folder:
  python make_seeds_pilot.py REVISION            (PYTHONPATH = iso-tools)
  python make_seeds_pilot.py --local DIR         (write scope/actions for a dry run)
No keys are made here: every key is made inside its own VM by `arbiter join`
and `arbiter hub-key` / `hub-tls`, as in docs/owner-pilot.md.
"""

import io
import json
import os
import pathlib
import subprocess
import sys
from datetime import UTC, datetime, timedelta

cwd = pathlib.Path.cwd()
repo = cwd.parent / 'arbiter-upload'
run_name = 'pilot'
app = '/opt/arbiter-pilot'


def config_files(base: str) -> dict[str, bytes]:
    now = datetime.now(UTC)
    scope = {
        'authorized_by': 'Brett (owner), T16 owner pilot stage 1, isolated GNS3 lab, no uplink',
        'window': {
            'start': (now - timedelta(hours=1)).isoformat(),
            'end': (now + timedelta(hours=3)).isoformat(),
        },
        'read_roots': [f'{base}/shared'],  # the one test folder
        'roles': {'operator': ['status_probe', 'read_file']},
        'lab_mode': False,
    }
    actions = (repo / 'config' / 'actions.example.yaml').read_text(encoding='utf-8')
    marker = '  status_probe:\n    category: diag\n    risk: none\n'
    assert actions.count(marker) == 1, 'actions.example.yaml layout changed'
    # Pilot rule: every action needs a human yes, so status_probe is risk low here.
    actions = actions.replace(marker, marker.replace('risk: none', 'risk: low'))
    return {'scope.yml': json.dumps(scope).encode(), 'pilot-actions.yaml': actions.encode()}


if sys.argv[1] == '--local':
    base = pathlib.Path(sys.argv[2])
    base.mkdir(parents=True, exist_ok=True)
    for name, data in config_files(base.as_posix()).items():
        (base / name).write_bytes(data)
    print(f'local dry-run config written to {base}')
    sys.exit(0)

import zipfile

import pycdlib

revision = subprocess.check_output(
    ['git', '-C', str(repo), 'rev-parse', '--verify', sys.argv[1] + '^{commit}'], text=True,
).strip()
payload_path = pathlib.Path(f'payload-{run_name}.zip')
archive = subprocess.check_output(['git', '-C', str(repo), 'archive', '--format=zip', revision, 'src'])
with zipfile.ZipFile(payload_path, 'w', compression=zipfile.ZIP_DEFLATED) as payload:
    with zipfile.ZipFile(io.BytesIO(archive)) as src:
        for name in src.namelist():
            if not name.endswith('/'):
                payload.writestr(name, src.read(name))
    for wheel in pathlib.Path('wheels').glob('*.whl'):
        with zipfile.ZipFile(wheel) as unpack:
            for name in unpack.namelist():
                if not name.endswith('/'):
                    payload.writestr('site/' + name, unpack.read(name))

userdata = '''#cloud-config
package_update: false
package_upgrade: false
package_reboot_if_required: false
runcmd:
  - [bash, -c, 'exec > /dev/ttyS1 2>&1; mkdir -p /mnt/arbiter-seed && mount -o ro -L CIDATA /mnt/arbiter-seed && bash /mnt/arbiter-seed/run.sh']
'''

for role, address in [('receiver', '192.0.2.10'), ('sender', '192.0.2.11')]:
    network = f'''version: 2
ethernets:
  labnic:
    match:
      name: 'en*'
    dhcp4: false
    dhcp6: false
    accept-ra: false
    link-local: []
    optional: true
    addresses: [{address}/24]
'''
    script = f'''#!/bin/bash
set -eu
echo 'ARBTEST Bootstrap {role} {run_name} {revision}'
seed=/mnt/arbiter-seed
app={app}
install -d -m 700 "$app"
python3 -m zipfile -e "$seed/payload.zip" "$app"
if [ -f "$seed/scope.yml" ]; then
  install -m 600 "$seed/scope.yml" "$app/scope.yml"
  install -m 600 "$seed/pilot-actions.yaml" "$app/pilot-actions.yaml"
fi
export PYTHONPATH="$app/src:$app/site"
python3 -c 'import cryptography, websockets, pydantic, yaml; print("ARBTEST imports ok, cryptography", cryptography.__version__)'
python3 -u "$seed/harness.py" {role}
'''
    iso = pycdlib.PyCdlib()
    iso.new(interchange_level=3, rock_ridge='1.09', joliet=3, vol_ident='CIDATA')
    files = [
        ('user-data', 'USERDATA.', userdata.encode()),
        ('meta-data', 'METADATA.',
         f'instance-id: arbiter-{role}-{run_name}-{revision[:7]}\nlocal-hostname: arbiter-{role}\n'.encode()),
        ('network-config', 'NETWORK.', network.encode()),
        ('run.sh', 'RUN.SH', script.encode()),
        ('harness.py', 'HARNESS.PY', pathlib.Path('guest_harness_pilot.py').read_bytes()),
        ('payload.zip', 'PAYLOAD.ZIP', payload_path.read_bytes()),
    ]
    if role == 'receiver':  # only the station's machine holds its policy
        for name, data in config_files(app).items():
            iso_name = 'SCOPE.YML' if name == 'scope.yml' else 'PILOTACT.YAM'
            files.append((name, iso_name, data))
    for name, iso_name, data in files:
        iso.add_fp(io.BytesIO(data), len(data), iso_path=f'/{iso_name};1', rr_name=name, joliet_path='/' + name)
    iso_path = f'{role}-seed-{run_name}.iso'
    iso.write(iso_path)
    iso.close()
    print(f'{role} seed ISO ready: {os.stat(iso_path).st_size} bytes | {revision}')
