"""Independent black-box acceptance for the protocol-freeze experiment."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(os.environ['TRIAL_WORKTREE'])/'tools/neural/eval/protocol_freeze.py'
class Acceptance(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), 'Implementation missing')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.protocol = self.root/'protocol.json'
        self.receipt = self.root/'receipt.json'
        self.protocol.write_text('{"z": [1, 2], "a": "é"}', encoding='utf-8')
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *map(str,args)], capture_output=True, text=True, timeout=15)
    def test_canonical_and_reordered(self):
        expected=hashlib.sha256('{"a":"é","z":[1,2]}'.encode()).hexdigest()
        result=self.run_cli('hash', self.protocol)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,expected+'\n')
        self.assertEqual(self.run_cli('freeze',self.protocol,self.receipt).returncode,0)
        self.protocol.write_text('{"a":"é", "z":[1,2]}')
        self.assertEqual(self.run_cli('check',self.protocol,self.receipt).returncode,0)
    def test_importable_canonical_hash(self):
        code = 'import runpy,sys; m=runpy.run_path(sys.argv[1]); print(m["canonical_hash"]({"b":2,"a":1}))'
        result=subprocess.run([sys.executable,'-c',code,str(SCRIPT)],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.strip(),hashlib.sha256(b'{"a":1,"b":2}').hexdigest())
    def test_mutation_and_exclusive_receipt(self):
        self.assertEqual(self.run_cli('freeze',self.protocol,self.receipt).returncode,0)
        before=self.receipt.read_bytes()
        self.assertNotEqual(self.run_cli('freeze',self.protocol,self.receipt).returncode,0)
        self.protocol.write_text('{"changed":true}')
        self.assertNotEqual(self.run_cli('check',self.protocol,self.receipt).returncode,0)
        self.assertEqual(before,self.receipt.read_bytes())
    def test_reject_invalid_protocol(self):
        for value in ['[]','null','{"a":1,"a":2}','{"x":{"a":1,"a":2}}','{"x":NaN}','{"x":Infinity}','{']:
            with self.subTest(value=value):
                self.protocol.write_text(value)
                result=self.run_cli('freeze',self.protocol,self.receipt)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('Traceback',result.stderr)
                self.assertFalse(self.receipt.exists())
    def test_invalid_receipts(self):
        digest=self.run_cli('hash',self.protocol).stdout.strip()
        for value in [{'schema_version':True,'sha256':digest},{'schema_version':2,'sha256':digest},{'schema_version':1,'sha256':'g'*64},{'schema_version':1,'sha256':digest,'extra':0},{}]:
            self.receipt.write_text(json.dumps(value))
            self.assertNotEqual(self.run_cli('check',self.protocol,self.receipt).returncode,0)
        self.receipt.write_text('{"schema_version":1,"sha256":"'+digest+'","sha256":"'+digest+'"}')
        self.assertNotEqual(self.run_cli('check',self.protocol,self.receipt).returncode,0)
    def test_alias_and_missing(self):
        before=self.protocol.read_bytes()
        self.assertNotEqual(self.run_cli('freeze',self.protocol,self.protocol).returncode,0)
        self.assertEqual(before,self.protocol.read_bytes())
        result=self.run_cli('check',self.protocol,self.receipt)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn('Traceback',result.stderr)

if __name__=='__main__': unittest.main(verbosity=2)
