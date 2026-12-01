import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from coordinator.native_bridge import NativeBridge,source_digest,policy_hash
from coordinator.store import GateError

class NativeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.source=root/'source';self.source.mkdir();(self.source/'worker.py').write_text('print("approved")')
        config=root/'runner.json';config.write_text('{}')
        self.policy={'project_root':str(self.source),'python':'/trusted/python','runner_config':str(config),'runner_config_sha256':hashlib.sha256(config.read_bytes()).hexdigest(),'source_digest':source_digest(self.source),'state_dir':str(root/'private'),'templates':{'smoke':{'parameters':{'episodes':{'type':'integer','min':1,'max':2,'default':2}},'timeout_seconds':30,'job':{'config':{}}}}}
        self.job={'id':'host_'+'a'*32,'template':'smoke','parameters':{'episodes':2},'lease':'private','policy_hash':policy_hash(self.policy)}
    def test_finished_job_reconnect_retries_only_immutable_result_not_execution(self):
        reports=[]
        def rpc(method,args):
            if method=='claim_host_job':return self.job
            reports.append(args)
            if len(reports)==1:raise ConnectionError('lost response')
            return {'reused':True}
        bridge=NativeBridge(self.policy,rpc)
        bridge._runner=Mock(return_value={'state':'succeeded','progress':{'hands':15,'checkpoint_age':2,'memory':{'device':'macOS MPS'}}})
        with patch('coordinator.native_bridge.subprocess.Popen') as spawn:
            with self.assertRaises(ConnectionError):bridge.step()
            self.assertTrue(bridge.journal.exists())
            bridge.step();spawn.assert_not_called()
        self.assertEqual(reports[0]['result']['hands'],15);self.assertEqual(reports[0]['result']['memory']['device'],'macOS MPS')
        self.assertEqual(reports[0],reports[1]);self.assertEqual(bridge._runner.call_count,2)
        self.assertFalse(bridge.journal.exists())
    def test_native_side_revalidates_bounds_and_source_snapshot(self):
        self.job['parameters']['episodes']=999
        bridge=NativeBridge(self.policy,lambda *args:self.job)
        with self.assertRaises(GateError):bridge.step()
        self.job['parameters']['episodes']=2
        (self.source/'worker.py').write_text('changed')
        with self.assertRaises(GateError):bridge.step()
    def test_job_identifier_cannot_escape_private_state(self):
        self.job['id']='../../escape'
        bridge=NativeBridge(self.policy,lambda *args:self.job)
        with self.assertRaises(GateError):bridge.step()

    def test_launch_service_does_not_require_login_shell_path(self):
        from tools.workbench_vm import guest
        info=Mock(stdout=json.dumps({'record':{'config':{'isolated':True,'forward_ssh_agent':False,'default_username':'workbench'}}}))
        with patch('tools.workbench_vm.shutil.which',return_value=None), patch('tools.workbench_vm.subprocess.run',side_effect=[info,Mock()]) as run:
            guest(['true'])
            self.assertEqual(run.call_args_list[0].args[0][0],str(Path.home()/'.orbstack/bin/orb'))
            self.assertEqual(run.call_args_list[1].args[0][0],str(Path.home()/'.orbstack/bin/orb'))
