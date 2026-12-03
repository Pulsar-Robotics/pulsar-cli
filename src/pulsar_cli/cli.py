"""Operator-facing diagnostics using the documented S1 SDK 0.1.0 contract."""
import argparse
from contextlib import contextmanager
import dataclasses
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time
import zipfile

from . import __version__
from . import bundles, profiles


class CLIError(Exception):
    def __init__(self, code, message, exit_code=1):
        super().__init__(message)
        self.code, self.exit_code = code, exit_code


def clean(value):
    """Produce strict JSON, preserve unknowns, and redact credentials recursively."""
    if dataclasses.is_dataclass(value):
        value = dataclasses.asdict(value)
    if hasattr(value, 'tolist'):
        value = value.tolist()
    if isinstance(value, dict):
        return {str(k): '[redacted]' if re.search(r'token|secret|password|pairing|authorization', str(k), re.I) else clean(v) for k,v in value.items()}
    if isinstance(value, (tuple,list)):
        return [clean(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, str):
        return re.sub(r'p1link://\S+', '[redacted pairing]', value)
    if value is None or isinstance(value, (str,int,float,bool)):
        return value
    raise CLIError('serialization', 'The SDK returned an unsupported data type.')


def emit(value, json_mode=False, stream=None):
    stream = stream or sys.stdout
    print(json.dumps(clean(value), ensure_ascii=False, allow_nan=False, indent=None if json_mode else 2), file=stream, flush=True)


def sdk_module():
    try:
        return importlib.import_module('p1_sdk')
    except ImportError:
        raise CLIError('sdk_missing', 'Install the Pulsar S1 SDK from the team release: python -m pip install /path/to/p1_ros2_0.1.0/src/p1_sdk. ROS is not required.', 3) from None


def positive(value):
    n = float(value)
    if not math.isfinite(n) or n <= 0:
        raise argparse.ArgumentTypeError('must be finite and greater than zero')
    return n


def basename(value):
    if not value or value in {'.','..'} or any(c in value for c in '/\\:\x00'):
        raise argparse.ArgumentTypeError('must be a single session or file name, not a path')
    return value


def parser():
    p = argparse.ArgumentParser(prog='pulsar', description='Pulsar S1 developer CLI: bundles, execution, telemetry and sessions.')
    p.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    p.add_argument('--json', action='store_true', help='strict JSON; watch emits one JSON object per line')
    target=p.add_mutually_exclusive_group()
    target.add_argument('--pairing', type=Path, help='path to pairing file; never paste a pairing code into the command line')
    target.add_argument('--fake', action='store_true', help='use the upstream SDK stand-in agent (no physics)')
    target.add_argument('--profile', help='saved reference to a pairing file')
    p.add_argument('--model', choices=['p1_v4','p1_v4_noarms'], help='refuse a different robot model')
    p.add_argument('--timeout', type=positive, default=15, help='connection/query timeout in seconds')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('doctor',help='check local installation without connecting')
    login=sub.add_parser('login',help='verify pairing and save a local profile reference')
    login.add_argument('name',nargs='?',default='default')
    logout=sub.add_parser('logout',help='remove a local profile; does not revoke robot credentials')
    logout.add_argument('name',nargs='?',default='default')
    bundle=sub.add_parser('bundle',help='local phase recipes; no robot deployment API yet').add_subparsers(dest='operation',required=True)
    new=bundle.add_parser('new');new.add_argument('path',type=Path);new.add_argument('--phase',required=True)
    for action in ('validate','compile','info'):
        command=bundle.add_parser(action);command.add_argument('path',type=Path)
        if action=='compile':command.add_argument('--output',type=Path,required=True)
    install=bundle.add_parser('install',help='unavailable: SDK has no deployment API');install.add_argument('path',type=Path)
    execution=sub.add_parser('execution',help='start, stop or observe SDK phases').add_subparsers(dest='operation',required=True)
    start=execution.add_parser('start',help='start a phase and stay attached until it ends; gate remains disarmed')
    recipe=start.add_mutually_exclusive_group(required=True)
    recipe.add_argument('--phase');recipe.add_argument('--bundle',type=Path)
    start.add_argument('--options',type=Path,help='JSON options file, only with --phase')
    start.add_argument('--duration',type=positive,default=180,help='maximum attached runtime in seconds; then request stop')
    execution.add_parser('stop',help='request phase quit; not an emergency stop')
    trace=execution.add_parser('trace',help='poll SDK phase/lease status as NDJSON')
    trace.add_argument('--hz',type=positive,default=2);trace.add_argument('--count',type=int,default=0)
    service=sub.add_parser('service').add_subparsers(dest='operation',required=True)
    service.add_parser('list',help='unavailable: SDK has no service registry')
    echo=service.add_parser('echo',help='observe SDK robot telemetry')
    echo.add_argument('service',choices=['robot']);echo.add_argument('event',choices=['state'])
    echo.add_argument('--hz',type=positive,default=2);echo.add_argument('--count',type=int,default=0)
    log=sub.add_parser('log',help='read robot logs');log.add_argument('--lines',type=int,default=100)
    log.set_defaults(operation='logs')
    robot=sub.add_parser('robot',help='read robot state').add_subparsers(dest='operation',required=True)
    for name in ['status','readiness','phases']:
        robot.add_parser(name)
    watch=robot.add_parser('watch',help='sample current telemetry; Ctrl-C closes only this client')
    watch.add_argument('--hz',type=positive,default=2)
    watch.add_argument('--count',type=int,default=0,help='number of samples; 0 means until Ctrl-C')
    logs=robot.add_parser('logs');logs.add_argument('--lines',type=int,default=100)
    sessions=sub.add_parser('sessions',help='inspect and download session records').add_subparsers(dest='operation',required=True)
    sessions.add_parser('list')
    files=sessions.add_parser('files');files.add_argument('folder',type=basename)
    fetch=sessions.add_parser('fetch');fetch.add_argument('folder',type=basename);fetch.add_argument('name',type=basename);fetch.add_argument('--output',type=Path,required=True);fetch.add_argument('--transfer-timeout',type=positive,default=600)
    journal=sub.add_parser('journal',help='read a local SDK journal');journal.add_argument('file',type=Path);journal.add_argument('--csv',type=Path)
    return p


@contextmanager
def connected(args, sdk):
    agent=None;robot=None
    try:
        if args.fake:
            module=importlib.import_module('p1_sdk.fake_agent')
            agent=module.FakeAgent(model=args.model or 'p1_v4',live=True).start()
            pairing=agent.url
        else:
            pairing=args.pairing or Path.home()/'.p1'/'pairing.txt'
            pairing=pairing.expanduser()
            if not pairing.is_file():
                raise CLIError('pairing_missing','Provide --pairing /path/to/pairing.txt, or use --fake.',2)
            pairing=str(pairing)
        robot=sdk.Robot(pairing,app_version=f'pulsar-cli/{__version__}',expect_model=args.model,allowed_phases=getattr(args,'allowed_phases',[]),connect_timeout_s=args.timeout).start()
        if not robot.wait_connected(args.timeout):
            raise CLIError('connection_failed','Could not connect. Check the pairing file, certificate, model, network and client capacity.',4)
        yield robot
    finally:
        try:
            if robot is not None: robot.close()
        finally:
            if agent is not None: agent.close()


def fetch_file(robot,args):
    dest=args.output.expanduser().absolute()
    if dest.exists():
        raise CLIError('destination_exists','Destination exists; select a new output file.',2)
    if not dest.parent.is_dir():
        raise CLIError('destination_missing','Output parent directory does not exist.',2)
    fd,tmp=tempfile.mkstemp(prefix='.pulsar-download-',dir=dest.parent)
    os.close(fd)
    try:
        expected,reported,size=robot.get_file(args.folder,args.name,tmp,timeout=args.transfer_timeout)
        with open(tmp,'rb') as f:
            digest=hashlib.sha256()
            for block in iter(lambda:f.read(1024*1024),b''):digest.update(block)
        actual=digest.hexdigest()
        if actual!=expected or actual!=reported or Path(tmp).stat().st_size!=size:
            raise CLIError('checksum','Downloaded file did not match the robot checksum or byte count.',5)
        # Exclusive creation also protects against a destination appearing during transfer.
        created=False
        try:
            with open(dest,'xb') as target,open(tmp,'rb') as source:
                created=True;shutil.copyfileobj(source,target)
        except BaseException:
            if created:dest.unlink(missing_ok=True)
            raise
        return {'path':str(dest),'sha256':actual,'bytes':size}
    finally:
        Path(tmp).unlink(missing_ok=True)


def execution(robot,args):
    if args.operation=='stop':
        robot.stop_phase()
        emit({'stop_requested':True,'phase_end_confirmed':False},args.json)
        return 0
    if args.operation=='trace':
        count=0
        while args.count==0 or count<args.count:
            if not robot.connected:raise CLIError('disconnected','Robot disconnected.',4)
            # Query the agent rather than emitting cached local state.
            emit({'sampled_at':time.time(),'status':robot.query('status',timeout=args.timeout)},True)
            count+=1
            if args.count==0 or count<args.count:time.sleep(1/args.hz)
        return 0
    started=False;ended=False
    if robot.phase is not None:
        raise CLIError('phase_active','A phase is already running. Inspect execution trace before starting another.',4)
    try:
        # start_phase itself disarms the SDK gate. No arm/velocity commands are sent.
        info=robot.start_phase(args.phase,args.phase_options,timeout=args.timeout)
        started=True
        folder=info['folder']
        emit({'event':'phase.started','result':info},True)
        result=robot.wait_phase_end(folder,timeout=args.duration)
        if result is None:
            raise CLIError('execution_timeout','Phase exceeded the attached runtime; a stop will be requested.',4)
        ended=True
        emit({'event':'phase.ended','result':result},True)
        return 0
    finally:
        # Also handle Ctrl-C and a start request whose acknowledgement timed out.
        owns_pending=(robot.lease_mine and robot.phase is not None and robot.phase.get('name')==args.phase)
        if not ended and (started or owns_pending):
            try:robot.stop_phase()
            except Exception:
                emit({'error':{'code':'stop_unconfirmed','message':'Could not confirm the stop request. Check the robot locally.'}},True,sys.stderr)


def run(args):
    if args.command=='bundle':
        if args.operation=='install':raise CLIError('unsupported','The documented S1 SDK has no bundle deployment API. Archive installation is unavailable.',6)
        try:result=bundles.run(args)
        except (ValueError,KeyError,zipfile.BadZipFile):raise CLIError('invalid_bundle','Invalid bundle: check schema, paths, checksums and size limits.',2) from None
        emit(result,args.json);return 0
    if args.command=='logout':
        profiles.remove(args.name)
        emit({'profile':args.name,'removed':True,'robot_credentials_revoked':False},args.json);return 0
    if args.command=='service':
        if args.operation=='list':raise CLIError('unsupported','The documented S1 SDK has no service discovery API. Supported stream: service echo robot state.',6)
        args.command='robot';args.operation='watch'
    if args.command=='execution' and args.operation=='start':
        if args.bundle:
            if args.options:raise CLIError('invalid','--options is only supported with --phase.',2)
            try:data,_=bundles.inspect_archive(args.bundle)
            except (ValueError,KeyError,zipfile.BadZipFile):raise CLIError('invalid_bundle','Invalid bundle archive.',2) from None
            args.phase=data['phase'];args.phase_options=data['options']
        else:
            args.phase_options=bundles.read_json(args.options.read_text(encoding='utf-8')) if args.options else {}
            if not isinstance(args.phase_options,dict):raise CLIError('invalid','Options must be a JSON object.',2)
            json.dumps(args.phase_options,allow_nan=False)
        args.allowed_phases=[args.phase]
    if args.command=='login':
        if args.fake or args.profile or not args.pairing:
            raise CLIError('invalid','Use --pairing FILE login NAME to save a verified profile.',2)
        if profiles.path(args.name).exists():raise CLIError('profile_exists','Profile already exists; choose another name or log out first.',2)
    elif getattr(args,'profile',None):
        args.pairing,profile_model=profiles.load(args.profile)
        if args.model and profile_model and args.model!=profile_model:raise CLIError('model_conflict','Explicit model conflicts with the saved profile.',2)
        args.model=args.model or profile_model
    if getattr(args,'operation',None) in {'watch','trace'} and (args.count<0 or args.hz>50):
        raise CLIError('invalid','--count must be nonnegative and --hz must not exceed 50.',2)
    if args.command=='doctor':
        try:sdk=sdk_module();version=getattr(sdk,'__version__','unknown');available=True
        except CLIError:version=None;available=False
        emit({'cli_version':__version__,'python':sys.version.split()[0],'sdk_available':available,'sdk_version':version,'ros_required':False,'openssl_available':shutil.which('openssl') is not None,'next_step':None if available else 'Install the team-provided p1_sdk release; see README.'},args.json)
        return 0 if available else 3
    sdk=sdk_module()
    if args.command=='journal':
        module=importlib.import_module('p1_sdk.journal');j=module.read_journal(str(args.file.expanduser()))
        if args.csv:
            # Reserve output exclusively so an existing export cannot be overwritten.
            with args.csv.expanduser().open('x'):pass
            try:module.write_csv(j,str(args.csv.expanduser()))
            except BaseException:args.csv.expanduser().unlink(missing_ok=True);raise
        emit({'meta':j['meta'],'columns':j['columns'],'rows':len(j['rows']),'events':j['events'],'csv':str(args.csv) if args.csv else None},args.json);return 0
    if getattr(args,'operation',None)=='watch' and (args.count<0 or args.hz>50):
        raise CLIError('invalid','--count must be nonnegative and --hz must not exceed 50.',2)
    if getattr(args,'operation',None)=='logs' and not 1<=args.lines<=2000:
        raise CLIError('invalid','--lines must be between 1 and 2000.',2)
    with connected(args,sdk) as robot:
        if args.command=='login':
            profiles.save(args.name,args.pairing,args.model)
            emit({'profile':args.name,'connection_verified':True,'credentials_copied':False},args.json);return 0
        if args.command=='execution':return execution(robot,args)
        if args.command=='sessions':
            if args.operation=='fetch':result=fetch_file(robot,args)
            elif args.operation=='files':result=robot.query('session.files',{'folder':args.folder},timeout=args.timeout)
            else:result=robot.query('sessions.list',timeout=args.timeout)
        elif args.operation=='phases':
            # Robot.phases() is filtered by allowed_phases, intentionally empty for this client.
            result=robot.query('readiness',timeout=args.timeout)
        elif args.operation=='logs':result=robot.query('logs.tail',{'lines':args.lines},timeout=args.timeout)
        elif args.operation=='watch':
            deadline=time.monotonic()+args.timeout;count=0;last_seq=None
            while args.count==0 or count<args.count:
                if not robot.connected:raise CLIError('disconnected','Robot disconnected; no stale sample will be emitted.',4)
                state=robot.state
                if state is None or state.seq == last_seq:
                    if time.monotonic()>=deadline:raise CLIError('telemetry_timeout','No fresh telemetry arrived before the timeout.',4)
                    time.sleep(.05);continue
                last_seq=state.seq;deadline=time.monotonic()+args.timeout
                emit({'sampled_at':time.time(),'telemetry_hz':robot.telemetry_hz(),'state':state},True);count+=1
                if args.count==0 or count<args.count:time.sleep(1/args.hz)
            return 0
        else:result=robot.query(args.operation,timeout=args.timeout)
        emit(result,args.json)
    return 0


def main(argv=None):
    args=parser().parse_args(argv)
    try:return run(args)
    except KeyboardInterrupt:return 130
    except CLIError as e:
        emit({'error':{'code':e.code,'message':str(e)}},args.json,sys.stderr);return e.exit_code
    except (OSError,ValueError,TypeError) as e:
        emit({'error':{'code':'local_error','message':f'{type(e).__name__}: check input files, permissions and SDK compatibility.'}},args.json,sys.stderr);return 2
    except Exception as e:
        # Never echo arbitrary SDK exceptions: they may contain a pairing token.
        code=getattr(e,'code','sdk_error')
        if code not in {'pin','auth','busy','refused','invalid','not_found','lease','failed','closed','timeout','protocol'}:code='sdk_error'
        emit({'error':{'code':code,'message':'SDK operation failed. Check robot readiness and the SDK documentation.'}},args.json,sys.stderr);return 4
