"""只读调度取证：从 /proc 观测指定进程的每线程 CPU 进度与运行队列等待。

不 ptrace、不订阅 DDS、不改任何进程状态。判据：
  run_delay(schedstat 第 2 列) 增长   -> 线程已就绪但没被调度（被抢占/饿死）
  run_delay 不增长而 state=S         -> 线程主动阻塞在内核等待点（看 wchan/syscall）
用法: python3 qoder_sched_probe.py <秒> <进程名关键字> [...]
"""
import json
import os
import sys
import time

CLK = os.sysconf('SC_CLK_TCK')
ME = os.getpid()


def find_pids(keys):
    out = {}
    for pid in (d for d in os.listdir('/proc') if d.isdigit()):
        if int(pid) == ME:
            continue
        try:
            with open(f'/proc/{pid}/comm') as f:
                comm = f.read().strip()
            if not comm or not any(k == comm or k.startswith(comm) for k in keys):
                continue
            with open(f'/proc/{pid}/cmdline', 'rb') as f:
                cmd = f.read().replace(b'\0', b' ').decode('utf8', 'replace')
            out[int(pid)] = comm
        except OSError:
            continue
    return out


def rd(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def thread_rows(pid):
    rows = []
    base = f'/proc/{pid}/task'
    try:
        tids = os.listdir(base)
    except OSError:
        return rows
    for tid in tids:
        d = f'{base}/{tid}'
        stat = rd(f'{d}/stat', '')
        if ')' not in stat:
            continue
        f = stat.split(') ', 1)[1].split()
        ut = int(f[11])
        st = int(f[12])
        # schedstat: run_time_on_cpu, run_time_waiting_on_rq, timeslices
        ss = (rd(f'{d}/schedstat', '') or '').split()
        status = rd(f'{d}/status', '')
        nvc = vol = ''
        for line in status.splitlines():
            if line.startswith('nonvoluntary_ctxt_switches'):
                nvc = line.split(':')[1].strip()
            elif line.startswith('voluntary_ctxt_switches'):
                vol = line.split(':')[1].strip()
        rows.append({
            'tid': int(tid),
            'name': rd(f'{d}/comm', '') or '',
            'state': f[0],
            'cpu_ms': round((ut + st) * 1000.0 / CLK, 2),
            'run_ms': int(ss[0]) // 1_000_000 if len(ss) > 0 else None,
            'delay_ms': int(ss[1]) // 1_000_000 if len(ss) > 1 else None,
            'slices': int(ss[2]) if len(ss) > 2 else None,
            'nvcs': int(nvc) if nvc else None,
            'vcs': int(vol) if vol else None,
            'wchan': rd(f'{d}/wchan', '') or '',
            'syscall': (rd(f'{d}/syscall', '') or '').split()[0:1],
        })
    return rows


def cgroup_throttle(pid):
    cg = rd(f'/proc/{pid}/cgroup', '') or ''
    path = None
    for line in cg.splitlines():
        p = line.split(':', 2)
        if len(p) == 3 and p[0] == '0':
            path = p[2]
    if not path:
        return None
    for root in ('/sys/fs/cgroup', '/sys/fs/cgroup/cpu'):
        st = rd(os.path.join(root, path.lstrip('/'), 'cpu.stat'), '')
        if st:
            out = {}
            for line in st.splitlines():
                kv = line.split()
                if len(kv) == 2:
                    out[kv[0]] = int(kv[1])
            return out
    return None


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 120.0
    keys = set(sys.argv[2:]) or {'move_controller_node'}
    period = 0.02
    t_end = time.time() + dur
    last = {}
    miss = 0
    pids = {}
    t_scan = 0.0
    prev_t = None
    while time.time() < t_end:
        t0 = time.time()
        win = round(t0 - prev_t, 4) if prev_t is not None else None
        # An honest wall gap: if THIS unrelated process is starved, the stall is
        # machine-wide rather than specific to the Move callback group.
        if win is not None and win > 0.20:
            print(json.dumps({'ev': 'probe_starved', 'wall': round(t0, 6),
                              'win_s': win}), flush=True)
        prev_t = t0
        if t0 - t_scan > 2.0:
            pids = find_pids(keys)
            t_scan = t0
            if not pids:
                miss += 1
                print(json.dumps({'ev': 'no_match', 'keys': sorted(keys), 'n': miss}),
                      flush=True)
        for pid, comm in pids.items():
            prev = last.get(pid)
            rows = thread_rows(pid)
            now = {}
            for r in rows:
                now[r['tid']] = r
            if prev:
                for tid, r in now.items():
                    p = prev.get(tid)
                    if not p:
                        continue
                    dd = (r['delay_ms'] or 0) - (p['delay_ms'] or 0)
                    dr = (r['run_ms'] or 0) - (p['run_ms'] or 0)
                    dcpu = round((r['cpu_ms'] or 0) - (p['cpu_ms'] or 0), 2)
                    if dd >= 50 or dr < 0 or (r['state'] != p['state'] and dd >= 10):
                        print(json.dumps({
                            'ev': 'sched', 'wall': round(t0, 6), 'win_s': win,
                            'pid': pid,
                            'proc': comm, 'tid': tid, 'name': r['name'],
                            'state': r['state'], 'prev_state': p['state'],
                            'delay_inc_ms': dd, 'run_inc_ms': dr,
                            'cpu_inc_ms': dcpu, 'wchan': r['wchan'],
                            'syscall': r['syscall'],
                            'nvcs': r['nvcs'], 'vcs': r['vcs'],
                        }), flush=True)
            last[pid] = now
        # whole-process CPU freeze detector
        for pid in pids:
            tot = sum(r['cpu_ms'] or 0 for r in last.get(pid, {}).values())
            p = last.get(('tot', pid))
            if p is not None:
                gap = round(t0 - p[0], 4)
                inc = round(tot - p[1], 2)
                if gap > 0.30 and inc < 1.0:
                    print(json.dumps({'ev': 'proc_frozen', 'wall': round(t0, 6),
                                      'pid': pid, 'gap_s': gap,
                                      'cpu_inc_ms': inc}), flush=True)
            last[('tot', pid)] = (t0, tot)
        th = cgroup_throttle(max(pids)) if pids else None
        if th and th.get('nr_throttled', 0) != last.get('th'):
            print(json.dumps({'ev': 'cgroup_throttle', 'wall': round(t0, 6),
                              'win_s': win, 'stat': th}), flush=True)
            last['th'] = th.get('nr_throttled', 0)
        # self jitter: tells whether the whole machine stalls
        self_gap = round(time.time() - t0, 4)
        if self_gap > 0.20:
            print(json.dumps({'ev': 'sampler_self_gap', 'wall': round(t0, 6),
                              's': self_gap}), flush=True)
        time.sleep(max(0.0, period - self_gap))
    print(json.dumps({'ev': 'end', 'wall': round(time.time(), 6)}), flush=True)


if __name__ == '__main__':
    main()
