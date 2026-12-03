"""Local references to pairing files; no credentials are copied."""
import json
import os
from pathlib import Path
import re


def path(name):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}',name):
        raise ValueError('Invalid profile name.')
    root=Path(os.environ.get('PULSAR_CONFIG_DIR',str(Path.home()/'.pulsar')))
    return root/'profiles'/f'{name}.json'


def save(name,pairing,model):
    dest=path(name)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open('x',encoding='utf-8') as stream:
        json.dump({'pairing_file':str(pairing.expanduser().resolve()),'model':model},stream)


def load(name):
    data=json.loads(path(name).read_text(encoding='utf-8'))
    if not isinstance(data,dict) or not isinstance(data.get('pairing_file'),str):
        raise ValueError('Invalid profile.')
    if data.get('model') not in {None,'p1_v4','p1_v4_noarms'}: raise ValueError('Invalid profile model.')
    return Path(data['pairing_file']),data.get('model')


def remove(name):
    path(name).unlink()
