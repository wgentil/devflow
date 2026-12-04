"""Task 27h item 3: the PERF-6 cancellation report decides "exited" by the process sentinel.

CI ubuntu hit `stopped: False` for owned workers that were dead: on KeyboardInterrupt the coordinator and the executor's
manager thread both reap the same worker; the loser's poll gets ECHILD, `returncode` stays None and `is_alive()` stays
True, so the report was wrong and a later kill() could aim at a reaped (reusable) PID. Here the coordinator reaps the
owned workers itself before cancelling, which is the manager winning the reap, deterministically. The protected
regression test (test_platform_efficiency_regressions) is unchanged."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import unittest

import test_platform_efficiency as fixtures


@unittest.skipIf(os.name == 'nt', 'POSIX reaping race')
class ReapedWorkers(unittest.TestCase):
    temporary = fixtures.PlatformEfficiencyTests.temporary
    modules = fixtures.PlatformEfficiencyTests.modules

    def test_workers_reaped_elsewhere_are_reported_stopped_and_never_signalled(self):
        root = self.temporary()
        self.modules(root, ['import unittest,time,os\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n'
                            ' def test_slow(self):\n  Path(' + repr(str(root / str(i))) + ').write_text(str(os.getpid()))\n'
                            '  time.sleep(20)\n' for i in range(2)])
        program = root / 'control.py'
        answer = root / 'answer.json'
        program.write_text('''import json,os,signal,subprocess,sys,time
import multiprocessing.process as mp
from pathlib import Path
sys.path.insert(0,''' + repr(str(fixtures.ROOT / 'scripts')) + ''')
import platform_test_workers as w
signalled=[]
real_terminate,real_kill=mp.BaseProcess.terminate,mp.BaseProcess.kill
import threading
def terminate(self):  # the coordinator's own signals (the executor's manager thread signals on its own)
 if threading.current_thread() is threading.main_thread():signalled.append(['terminate',self.pid])
 return real_terminate(self)
def kill(self):
 if threading.current_thread() is threading.main_thread():signalled.append(['kill',self.pid])
 return real_kill(self)
mp.BaseProcess.terminate=terminate;mp.BaseProcess.kill=kill
def main():
 root=Path(''' + repr(str(root)) + '''); loader=w.PlanningLoader();suite=loader.discover(str(root))
 reaped=[]
 def interrupted(futures):
  end=time.monotonic()+4
  while not all((root/str(i)).exists() for i in range(2)) and time.monotonic()<end:time.sleep(.01)
  for i in range(2):
   pid=int((root/str(i)).read_text())
   reaped.append(pid)
   try:os.kill(pid,signal.SIGTERM);os.waitpid(pid,0)
   except (ProcessLookupError,ChildProcessError):pass  # the executor's manager thread already reaped it
  raise KeyboardInterrupt('owned cancellation after the reap')
 w.as_completed=interrupted
 other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
 try:
  result,meta=w.execute(suite,loader)
  Path(''' + repr(str(answer)) + ''').write_text(json.dumps({'meta':meta,'reaped':reaped,'signalled':signalled,
   'unrelated_alive':other.poll() is None}))
 finally:other.terminate();other.wait()
if __name__=='__main__':main()
''')
        child = subprocess.Popen([sys.executable, '-B', str(program)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        try:
            _stdout, stderr = child.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            _stdout, stderr = child.communicate(timeout=5)
            self.fail('cancellation did not finish')
        self.assertEqual(child.returncode, 0, stderr.decode())
        value = json.loads(answer.read_text())
        owned = value['meta'].get('owned_workers', [])
        self.assertEqual({row['pid'] for row in owned}, set(value['reaped']))
        self.assertTrue(all(row['stopped'] is True for row in owned), owned)
        self.assertEqual([call for call in value['signalled'] if call[1] in value['reaped']], [])
        self.assertTrue(value['unrelated_alive'])


if __name__ == '__main__':
    unittest.main()
