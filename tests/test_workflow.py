import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from pulsar_cli import cli, bundles, profiles
from test_cli import RobotDouble


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.env=patch.dict(os.environ,{'PULSAR_CONFIG_DIR':str(self.root/'config')})
        self.env.start();self.addCleanup(self.env.stop)
        self.pairing=self.root/'pair.txt';self.pairing.write_text('secret-value')
        self.robot=RobotDouble();self.robot.phase=None;self.robot.lease_mine=False
        self.starts=[];self.stops=[]
        def start(phase,options,timeout):
            self.starts.append((phase,options,timeout))
            self.robot.phase={'name':phase};self.robot.lease_mine=True
            return {'folder':'session1'}
        self.robot.start_phase=start
        self.robot.stop_phase=lambda:self.stops.append(True)
        self.robot.wait_phase_end=lambda folder,timeout:{'outcome':'success'}
        def factory(*args,**kwargs):
            self.robot.options=kwargs
            return self.robot
        self.sdk=SimpleNamespace(Robot=factory)
    def invoke(self,*args):
        out=io.StringIO();err=io.StringIO()
        with patch.object(cli,'sdk_module',return_value=self.sdk),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            code=cli.main(['--json',*args])
        return code,out.getvalue(),err.getvalue()
    def robot_command(self,*args):
        return self.invoke('--pairing',str(self.pairing),*args)
    def recipe(self):
        root=self.root/'demo';dest=self.root/'demo.pulsar-bundle'
        self.assertEqual(self.invoke('bundle','new',str(root),'--phase','readonly')[0],0)
        (root/'resources'/'notes.txt').write_text('resource')
        self.assertEqual(self.invoke('bundle','compile',str(root),'--output',str(dest))[0],0)
        return root,dest
    def test_bundle_roundtrip_without_sdk(self):
        with patch.object(cli,'sdk_module',side_effect=AssertionError('SDK should not load')):
            args=cli.parser().parse_args(['bundle','new',str(self.root/'offline'),'--phase','readonly'])
            with contextlib.redirect_stdout(io.StringIO()):self.assertEqual(cli.run(args),0)
        root,dest=self.recipe()
        code,out,err=self.invoke('bundle','info',str(dest))
        self.assertEqual(code,0,err)
        self.assertTrue(json.loads(out)['checksums_verified'])
        self.assertIn('resources/notes.txt',json.loads(out)['files'])
    def test_corrupted_archive(self):
        root,dest=self.recipe()
        with zipfile.ZipFile(dest) as z:files={n:z.read(n) for n in z.namelist()}
        files['resources/notes.txt']=b'modified'
        with zipfile.ZipFile(dest,'w') as z:
            for name,data in files.items():z.writestr(name,data)
        self.assertEqual(self.invoke('bundle','info',str(dest))[0],2)
        self.assertEqual(self.robot_command('execution','start','--bundle',str(dest))[0],2)
        self.assertFalse(self.starts)
    def test_archive_path_traversal(self):
        dest=self.root/'bad.zip'
        with zipfile.ZipFile(dest,'w') as z:z.writestr('../outside','bad')
        self.assertEqual(self.invoke('bundle','info',str(dest))[0],2)
    def test_bundle_refuses_overwrite(self):
        root,dest=self.recipe();before=dest.read_bytes()
        self.assertEqual(self.invoke('bundle','compile',str(root),'--output',str(dest))[0],2)
        self.assertEqual(dest.read_bytes(),before)
    def test_duplicate_manifest_key(self):
        with self.assertRaises(ValueError):bundles.read_json('{"phase":"a","phase":"b"}')
    def test_login_profile_logout(self):
        self.assertEqual(self.robot_command('login','lab')[0],0)
        saved=profiles.path('lab').read_text()
        self.assertNotIn('secret-value',saved)
        self.assertEqual(self.invoke('--profile','lab','robot','status')[0],0)
        self.assertEqual(self.invoke('logout','lab')[0],0)
        self.assertFalse(profiles.path('lab').exists())
    def test_failed_login_does_not_save(self):
        self.robot.connected=False
        self.assertEqual(self.robot_command('login','lab')[0],4)
        self.assertFalse(profiles.path('lab').exists())
    def test_login_existing_profile_does_not_connect(self):
        self.robot_command('login','lab');self.robot.closed=False
        self.assertEqual(self.robot_command('login','lab')[0],2)
        self.assertFalse(self.robot.closed)
    def test_execution_bundle_attached_and_disarmed(self):
        root,dest=self.recipe()
        code,out,err=self.robot_command('execution','start','--bundle',str(dest))
        self.assertEqual(code,0,err)
        self.assertEqual(self.starts,[('readonly',{},15)])
        self.assertEqual(self.robot.options['allowed_phases'],['readonly'])
        self.assertEqual([json.loads(line)['event'] for line in out.splitlines()],['phase.started','phase.ended'])
        self.assertFalse(self.stops)
        self.assertTrue(self.robot.closed)
    def test_execution_timeout_requests_stop(self):
        self.robot.wait_phase_end=lambda *a,**k:None
        self.assertEqual(self.robot_command('execution','start','--phase','readonly')[0],4)
        self.assertEqual(self.stops,[True]);self.assertTrue(self.robot.closed)
    def test_interruption_requests_stop(self):
        def interrupt(*a,**k):raise KeyboardInterrupt()
        self.robot.wait_phase_end=interrupt
        self.assertEqual(self.robot_command('execution','start','--phase','readonly')[0],130)
        self.assertEqual(self.stops,[True]);self.assertTrue(self.robot.closed)
    def test_refused_start_does_not_stop_another_client(self):
        def refused(*a,**k):raise RuntimeError('refused')
        self.robot.start_phase=refused
        self.assertEqual(self.robot_command('execution','start','--phase','readonly')[0],4)
        self.assertFalse(self.stops)
    def test_active_phase_not_replaced(self):
        self.robot.phase={'name':'other'}
        self.assertEqual(self.robot_command('execution','start','--phase','readonly')[0],4)
        self.assertFalse(self.starts);self.assertFalse(self.stops)
    def test_trace_queries_current_status(self):
        code,out,err=self.robot_command('execution','trace','--count','1')
        self.assertEqual(code,0,err);self.assertEqual(json.loads(out)['status'],{'op':'status'})
    def test_unavailable_commands_are_explicit(self):
        for args in [('bundle','install','anything'),('service','list')]:
            code,out,err=self.invoke(*args)
            self.assertEqual(code,6);self.assertEqual(json.loads(err)['error']['code'],'unsupported')
            self.assertFalse(self.robot.closed)


if __name__=='__main__':unittest.main()
