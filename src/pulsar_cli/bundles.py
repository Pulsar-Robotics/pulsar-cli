"""Local phase recipes. Archives are not robot-installable SDK artifacts."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import zipfile

MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 1024


def manifest(data):
    if not isinstance(data, dict) or set(data) != {'schema_version','name','version','phase','options'}:
        raise ValueError('Manifest must contain schema_version, name, version, phase and options.')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ValueError('Unsupported manifest schema.')
    for key in ('name','version','phase'):
        if not isinstance(data[key], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', data[key]):
            raise ValueError(f'Invalid {key}.')
    if not isinstance(data['options'], dict):
        raise ValueError('Options must be an object.')
    json.dumps(data, allow_nan=False)
    return data


def read_json(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result: raise ValueError('Duplicate JSON key.')
            result[key]=value
        return result
    return json.loads(raw, object_pairs_hook=unique)


def read_directory(path):
    root=Path(path).expanduser()
    if root.is_symlink() or not root.is_dir(): raise ValueError('Expected a regular bundle directory.')
    files={};total=0
    for item in sorted(root.rglob('*')):
        if item.is_symlink(): raise ValueError('Symlinks are not supported in bundles.')
        if item.is_dir(): continue
        rel=item.relative_to(root).as_posix()
        if rel != 'manifest.json' and not rel.startswith('resources/'):
            raise ValueError('Only manifest.json and resources/ are included in phase recipes.')
        total+=item.stat().st_size
        if total>MAX_BYTES or len(files)>=MAX_FILES: raise ValueError('Bundle exceeds size or file limit.')
        files[rel]=item.read_bytes()
    data=manifest(read_json(files['manifest.json']))
    return data,files


def inspect_archive(path):
    with zipfile.ZipFile(path) as archive:
        entries=archive.infolist()
        if len(entries)>MAX_FILES+1 or sum(x.file_size for x in entries)>MAX_BYTES+1024*1024:
            raise ValueError('Archive exceeds size or file limit.')
        names=[x.filename for x in entries]
        if len(set(names))!=len(names): raise ValueError('Duplicate archive entry.')
        for name in names:
            p=PurePosixPath(name)
            if p.is_absolute() or '..' in p.parts or '\\' in name or ':' in name or str(p)!=name:
                raise ValueError('Invalid archive path.')
            if name not in {'manifest.json','checksums.json'} and not name.startswith('resources/'):
                raise ValueError('Unexpected archive entry.')
        files={x.filename:archive.read(x) for x in entries}
    checks=read_json(files.pop('checksums.json'))
    actual={name:hashlib.sha256(raw).hexdigest() for name,raw in files.items()}
    if checks!=actual: raise ValueError('Bundle checksum mismatch.')
    return manifest(read_json(files['manifest.json'])),files


def run(args):
    if args.operation=='new':
        root=args.path.expanduser()
        data=manifest({'schema_version':1,'name':root.name,'version':'0.1.0','phase':args.phase,'options':{}})
        root.mkdir(parents=False,exist_ok=False)
        (root/'manifest.json').write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')
        (root/'resources').mkdir()
        return {'path':str(root.absolute()),'manifest':data,'kind':'local-phase-recipe'}
    if args.operation in {'validate','compile'}:
        data,files=read_directory(args.path)
        result={'manifest':data,'files':len(files),'valid':True,'robot_compatible':'unverified'}
        if args.operation=='compile':
            dest=args.output.expanduser().absolute()
            # Exclusive output protects earlier builds, including source files.
            with dest.open('xb') as stream:
                try:
                    with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                        for name,raw in files.items(): archive.writestr(name,raw)
                        archive.writestr('checksums.json',json.dumps({name:hashlib.sha256(raw).hexdigest() for name,raw in files.items()},sort_keys=True))
                except BaseException:
                    stream.close();dest.unlink(missing_ok=True);raise
            result['archive']=str(dest)
        return result
    data,files=inspect_archive(args.path)
    return {'manifest':data,'files':list(files),'checksums_verified':True,'kind':'local-phase-recipe'}
