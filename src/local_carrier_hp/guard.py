import sys, subprocess, time, os
from pathlib import Path

p = subprocess.Popen([sys.executable, "-u", *sys.argv[1:]])
while p.poll() is None:
    try:
        rss = int(Path(f"/proc/{p.pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        mem = Path("/sys/fs/cgroup/memory.current")
        if rss > 3_500_000_000 or (mem.exists() and int(mem.read_text()) > 6_500_000_000):
            p.kill()
            p.wait()
            sys.exit("stopped on memory guard")
    except (FileNotFoundError, ProcessLookupError):
        pass
    time.sleep(0.15)
sys.exit(p.returncode)
