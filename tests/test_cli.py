import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pulsar_cli import cli


class RobotDouble:
    def __init__(self, *args, **kwargs):
        self.options = kwargs
        self.closed = False
        self.connected = True
        self.state = SimpleNamespace(seq=1)
        self.calls = []
    def start(self): return self
    def wait_connected(self, timeout): return self.connected
    def close(self): self.closed = True
    def query(self, op, args=None, timeout=None):
        self.calls.append((op, args, timeout))
        return {'op': op}
    def get_file(self, folder, name, dest, timeout):
        Path(dest).write_bytes(b'recording')
        digest = hashlib.sha256(b'recording').hexdigest()
        return digest, digest, 9
    def telemetry_hz(self): return 50


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.pairing = self.root/'pairing.txt'
        self.pairing.write_text('test credential')
        self.robot = RobotDouble()
        self.sdk = SimpleNamespace(Robot=lambda *a, **k: self.make_robot(k))
    def make_robot(self, options):
        self.robot.options = options
        return self.robot
    def invoke(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, 'sdk_module', return_value=self.sdk), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(['--json', '--pairing', str(self.pairing), *args])
        return code, out.getvalue(), err.getvalue()
    def test_documented_queries(self):
        for args, op, payload in [(['robot','status'],'status',None), (['robot','phases'],'readiness',None), (['robot','logs','--lines','7'],'logs.tail',{'lines':7}), (['sessions','list'],'sessions.list',None), (['sessions','files','run1'],'session.files',{'folder':'run1'})]:
            with self.subTest(args=args):
                code, out, err = self.invoke(*args)
                self.assertEqual(code,0,err)
                self.assertEqual(self.robot.calls[-1],(op,payload,15))
                self.assertEqual(self.robot.options['allowed_phases'],[])
                self.assertTrue(self.robot.closed)
                self.assertEqual(json.loads(out)['op'],op)
    def test_redaction_and_unknowns(self):
        value=cli.clean({'token':'secret','nested':[float('nan'),float('inf'),'p1link://host?t=secret']})
        self.assertEqual(value,{'token':'[redacted]','nested':[None,None,'[redacted pairing]']})
    def test_connection_failure_closes(self):
        self.robot.connected=False
        self.assertEqual(self.invoke('robot','status')[0],4)
        self.assertTrue(self.robot.closed)
    def test_invalid_logs_does_not_connect(self):
        self.assertEqual(self.invoke('robot','logs','--lines','2001')[0],2)
        self.assertFalse(self.robot.closed)
    def test_sdk_error_does_not_leak(self):
        self.robot.query=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('credential-secret'))
        code,out,err=self.invoke('robot','status')
        self.assertEqual(code,4)
        self.assertNotIn('credential-secret',err)
        self.assertTrue(self.robot.closed)
    def test_download_verified(self):
        dest=self.root/'record.bin'
        code,out,err=self.invoke('sessions','fetch','run1','file','--output',str(dest))
        self.assertEqual(code,0,err)
        self.assertEqual(dest.read_bytes(),b'recording')
        self.assertEqual(json.loads(out)['bytes'],9)
        self.assertFalse(list(self.root.glob('.pulsar-download-*')))
    def test_download_rejects_bad_checksum(self):
        original=self.robot.get_file
        def bad(*a,**k):
            _,digest,size=original(*a,**k)
            return 'bad',digest,size
        self.robot.get_file=bad
        dest=self.root/'record.bin'
        self.assertEqual(self.invoke('sessions','fetch','run1','file','--output',str(dest))[0],5)
        self.assertFalse(dest.exists())
        self.assertFalse(list(self.root.glob('.pulsar-download-*')))
    def test_download_never_overwrites(self):
        dest=self.root/'record.bin';dest.write_text('keep')
        self.assertEqual(self.invoke('sessions','fetch','run1','file','--output',str(dest))[0],2)
        self.assertEqual(dest.read_text(),'keep')
    def test_stale_telemetry_times_out_and_closes(self):
        with patch.object(cli,'emit'), patch.object(cli.time,'sleep'), patch.object(cli.time,'monotonic',side_effect=[0,0,16]):
            self.assertEqual(self.invoke('robot','watch','--count','2')[0],4)
        self.assertTrue(self.robot.closed)
    def test_no_sdk_doctor(self):
        with patch.object(cli,'sdk_module',side_effect=cli.CLIError('sdk_missing','missing',3)),contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(['doctor']),3)
        self.assertFalse(json.loads(out.getvalue())['sdk_available'])
    def test_path_traversal_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as exc:
            cli.parser().parse_args(['sessions','files','../outside'])
        self.assertEqual(exc.exception.code,2)


if __name__ == '__main__': unittest.main()
