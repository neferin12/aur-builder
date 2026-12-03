#!/usr/bin/env python3
"""Verify kernel PID and OOM enforcement using disposable, tightly bounded containers."""
import json
from pathlib import Path
import subprocess
import uuid
ROOT = Path(__file__).resolve().parents[1]

def verify(program):
    name = 'aur-resource-test-' + uuid.uuid4().hex[:12]
    try:
        subprocess.run(['docker', 'create', '--name', name, '--user', '1000:1000', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges:true', '--security-opt', 'seccomp=' + str(ROOT / 'worker/src/build/seccomp.json'), '--read-only', '--cgroupns', 'private', '--memory', '64m', '--memory-swap', '64m', '--pids-limit', '32', '--cpus', '1', '--entrypoint', '/usr/bin/python', 'aur-builder-rootless-test', '-c', program], check=True, stdout=subprocess.DEVNULL)
        result = subprocess.run(['docker', 'start', '-a', name], capture_output=True, text=True, timeout=30)
        state = json.loads(subprocess.check_output(['docker', 'inspect', name], text=True))[0]
        assert result.returncode == state['State']['ExitCode'] == 0, (
            state['State'], result.stdout, result.stderr
        )
        assert state['HostConfig']['PidsLimit'] == 32
        assert state['HostConfig']['Memory'] == state['HostConfig']['MemorySwap'] == 64 * 1024 * 1024
        assert state['HostConfig']['ReadonlyRootfs']
    finally:
        subprocess.run(['docker', 'rm', '-f', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

verify('''import os, errno, signal
children=[]
try:
    for _ in range(100):
        pid=os.fork()
        if pid == 0:
            signal.pause()
            os._exit(0)
        children.append(pid)
    raise AssertionError('PID ceiling was bypassed')
except OSError as error:
    assert error.errno == errno.EAGAIN
    assert 0 < len(children) < 32
finally:
    for pid in children: os.kill(pid, signal.SIGKILL)
    for pid in children: os.waitpid(pid, 0)
''')

# Keep PID 1 alive so it can read the kernel's OOM counter before teardown.
verify('''import os
from pathlib import Path
import signal

def oom_kills():
    events = Path('/sys/fs/cgroup/memory.events.local').read_text()
    return int(dict(line.split() for line in events.splitlines())['oom_kill'])

before = oom_kills()
pid = os.fork()
if pid == 0:
    allocation = bytearray(128 * 1024 * 1024)
    os._exit(0)

_, status = os.waitpid(pid, 0)
assert os.waitstatus_to_exitcode(status) == -signal.SIGKILL, status
after = oom_kills()
assert after > before, (before, after)
''')
print('PID exhaustion contained and memory exhaustion triggered a kernel OOM kill inside the bounded container')
