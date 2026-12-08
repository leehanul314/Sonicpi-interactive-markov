"""
Sonic Pi 실시간 연주 중 자동 검증 모니터

  python3 live_monitor.py          # 수동 입력 (기존 sender.py처럼 숫자 입력) + 실시간 기록
  python3 live_monitor.py auto     # 자동 입력 (5~15초 간격 무작위 0~100) + 실시간 기록
  python3 live_monitor.py stats    # 지금까지 쌓인 로그로 통계 리포트 출력

연주할 때마다 로그가 CSV에 계속 '누적'되므로 여러 번 연주해서 표본을 모을 수 있음.
  transitions_log_v2.csv : Sonic Pi가 실제로 고른 전이 (이전 → 다음)
  cadence_log_v2.csv  : 종지 선택 결과
  rtt_log_v2.csv      : 입력 → Sonic Pi 반영 완료 → 응답까지 왕복 지연
"""
import csv
import math
import os
import random
import statistics
import sys
import threading
import time
from collections import Counter
from datetime import datetime


def chisquare(obs, exp):
    """scipy 없이 카이제곱 적합도 검정 (통계량, p값)"""
    stat = sum((o - e) ** 2 / e for o, e in zip(obs, exp))
    return stat, chi2_sf(stat, len(obs) - 1)


def chi2_sf(x, k):
    """자유도 k인 카이제곱 분포의 상단 확률 P(X > x)"""
    if x <= 0:
        return 1.0
    if k % 2 == 0:
        term, total = 1.0, 1.0
        for i in range(1, k // 2):
            term *= (x / 2) / i
            total += term
        return math.exp(-x / 2) * total
    total = math.erfc(math.sqrt(x / 2))
    term = math.sqrt(2 * x / math.pi) * math.exp(-x / 2)
    for i in range(1, (k - 1) // 2 + 1):
        total += term
        term *= x / (2 * i + 1)
    return total

LISTEN_PORT = 5005                 # Sonic Pi -> 파이썬
SONIC_PI = ("127.0.0.1", 4560)     # 파이썬 -> Sonic Pi
MUTATION = 0.10                    # Sonic Pi 코드의 무작위 전이 확률
AUTO_INTERVAL = (5, 15)            # 자동 입력 간격(초)

TRANS_LOG = "transitions_log_v2.csv"
CAD_LOG = "cadence_log_v2.csv"
RTT_LOG = "rtt_log_v2.csv"
SESSION = datetime.now().strftime("%Y%m%d-%H%M%S")

MATRICES = {
    "chord": [
        [2, 5, 2, 5, 3, 3, 5],
        [4, 2, 5, 4, 3, 3, 4],
        [3, 4, 2, 5, 5, 3, 3],
        [5, 3, 4, 2, 5, 4, 2],
        [4, 3, 4, 5, 2, 5, 2],
        [3, 3, 3, 4, 5, 2, 5],
        [6, 3, 3, 3, 3, 5, 2],
    ],
    "duration": [
        [3, 4, 4, 3, 2, 2],
        [4, 3, 3, 4, 3, 2],
        [4, 3, 3, 3, 4, 3],
        [3, 4, 3, 3, 3, 4],
        [2, 3, 4, 3, 3, 3],
        [2, 2, 3, 4, 3, 3],
    ],
    "pattern": [
        [2, 5, 3, 4, 2, 3],
        [3, 2, 5, 3, 4, 2],
        [2, 4, 2, 4, 3, 4],
        [3, 4, 3, 2, 4, 3],
        [2, 3, 4, 3, 2, 5],
        [5, 2, 3, 2, 4, 2],
    ],
}
CADENCE = {"periodic": [60, 30, 10], "final": [70, 30]}
KOR = {"chord": "화성", "duration": "음표 길이", "pattern": "반주 형태",
       "periodic": "8마디 종지", "final": "최종 종지"}

pending = {}
lock = threading.Lock()


def append_row(path, header, row):
    new = not os.path.exists(path)
    with lock, open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(header)
        w.writerow(row)


def start_server():
    from pythonosc import dispatcher, osc_server

    def on_transition(_addr, kind, prev, nxt, source="bar", *_):
        kind, source = str(kind), str(source)
        append_row(TRANS_LOG, ["session", "time", "kind", "prev", "next", "source"],
                   [SESSION, f"{time.time():.3f}", kind, int(prev), int(nxt), source])
        tag = "입력 트리거" if source == "input" else "마디 진행"
        print(f"  [전이·{tag}] {KOR.get(kind, kind)}: State {int(prev)} → State {int(nxt)}")

    def on_cadence(_addr, kind, choice):
        kind = str(kind)
        append_row(CAD_LOG, ["session", "time", "kind", "choice"],
                   [SESSION, f"{time.time():.3f}", kind, int(choice)])
        print(f"  [종지] {KOR.get(kind, kind)} 선택: {int(choice)}")

    def on_ack(_addr, msg_id, proc_ms, c_idx, d_idx, p_idx, accepted=1, *_):
        t1 = time.perf_counter()
        with lock:
            item = pending.pop(int(msg_id), None)
        if item is None:
            return
        t0, raw = item
        rtt = (t1 - t0) * 1000
        append_row(RTT_LOG, ["session", "time", "raw", "rtt_ms", "sonicpi_proc_ms", "c", "d", "p", "triggered"],
                   [SESSION, f"{time.time():.3f}", raw, f"{rtt:.4f}", f"{float(proc_ms):.4f}",
                    int(c_idx), int(d_idx), int(p_idx), int(accepted)])
        if int(accepted):
            print(f"  [반영] 입력 {raw} → 전이 발생: 화성 {int(c_idx)} / 길이 {int(d_idx)} / 반주 {int(p_idx)}"
                  f" | 왕복 {rtt:.3f} ms (Sonic Pi 내부 처리 {float(proc_ms):.3f} ms)")
        else:
            print(f"  [보류] 입력 {raw} → 종지 구간이라 전이 보류 | 왕복 {rtt:.3f} ms")

    d = dispatcher.Dispatcher()
    d.map("/transition", on_transition)
    d.map("/cadence", on_cadence)
    d.map("/ack", on_ack)
    server = osc_server.ThreadingOSCUDPServer(("127.0.0.1", LISTEN_PORT), d)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def send_input(client, raw, msg_id):
    with lock:
        pending[msg_id] = (time.perf_counter(), raw)
    client.send_message("/number", [float(raw), int(msg_id)])
    print(f"-> 소닉파이로 외부 데이터 [{raw}] 전송")


def run_manual():
    from pythonosc import udp_client
    client = udp_client.SimpleUDPClient(*SONIC_PI)
    server = start_server()
    print("외부 데이터 연동 + 검증 모니터 시작 (숫자 입력, q로 종료)")
    msg_id = 0
    while True:
        user_input = input("외부 데이터 치환 수치 입력: ")
        if user_input.strip() == "q":
            break
        try:
            raw = float(user_input)
        except ValueError:
            print("⚠ 숫자로만 입력해주세요!")
            continue
        msg_id += 1
        send_input(client, raw, msg_id)
    server.shutdown()
    print_summary()


def run_auto():
    from pythonosc import udp_client
    client = udp_client.SimpleUDPClient(*SONIC_PI)
    server = start_server()
    print(f"자동 입력 모드: {AUTO_INTERVAL[0]}~{AUTO_INTERVAL[1]}초 간격 (Ctrl+C로 종료)")
    msg_id = 0
    try:
        while True:
            msg_id += 1
            send_input(client, float(random.randint(0, 100)), msg_id)
            time.sleep(random.uniform(*AUTO_INTERVAL))
    except KeyboardInterrupt:
        pass
    server.shutdown()
    print_summary()


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def print_summary():
    t = Counter(r["kind"] for r in read_csv(TRANS_LOG))
    print(f"\n지금까지 누적: 화성 {t['chord']}회, 길이 {t['duration']}회, 반주 {t['pattern']}회 전이"
          f" / 입력 응답 {len(read_csv(RTT_LOG))}회. 통계는 'python3 live_monitor.py stats'")


def run_stats():
    
    rows = read_csv(TRANS_LOG)
    counts = {k: Counter() for k in MATRICES}
    for r in rows:
        if r["kind"] in counts:
            counts[r["kind"]][(int(r["prev"]), int(r["next"]))] += 1
    sessions = len({r["session"] for r in rows})
    results = []
    for kind, matrix in MATRICES.items():
        n = len(matrix)
        for s, row in enumerate(matrix):
            obs = [counts[kind][(s, j)] for j in range(n)]
            N = sum(obs)
            if N == 0:
                results.append((kind, s, 0, None, n - 1, None, None))
                continue
            probs = [(1 - MUTATION) * w / sum(row) + MUTATION / n for w in row]
            exp = [N * p for p in probs]
            stat, p = chisquare(obs, exp)
            results.append((kind, s, N, stat, n - 1, p, min(exp)))
    tested = [r for r in results if r[5] is not None]
    alpha = 0.05 / max(len(tested), 1)

    print("=" * 66)
    print(f"전이 검증 (연주 {sessions}회 누적, 뮤테이션 {MUTATION:.0%} 반영,"
          f" Bonferroni α = {alpha:.4f})")
    print("=" * 66)
    for kind in MATRICES:
        total = sum(counts[kind].values())
        print(f"\n[{KOR[kind]}] 총 {total}회")
        print("  출발상태, N, χ², df, p")
        for k, s, N, stat, df, p, min_e in results:
            if k != kind:
                continue
            if p is None:
                print(f"  State {s}, 0, -, {df}, -   (아직 방문 없음)")
                continue
            note = "  ← 유의" if p < alpha else ""
            if min_e < 5:
                note += "  (기대 5 미만 칸 있음: 표본 더 필요)"
            print(f"  State {s}, {N}, {stat:.2f}, {df}, {p:.3f}{note}")

    cad = read_csv(CAD_LOG)
    if cad:
        print("\n[종지 선택]")
        for kind, w in CADENCE.items():
            obs = [sum(1 for r in cad if r["kind"] == kind and int(r["choice"]) == i)
                   for i in range(len(w))]
            N = sum(obs)
            if N == 0:
                continue
            exp = [N * x / sum(w) for x in w]
            stat, p = chisquare(obs, exp)
            print(f"  {KOR[kind]}: N={N}, 관측 {obs}, 기대 {[round(e, 1) for e in exp]},"
                  f" χ²={stat:.2f}, df={len(w) - 1}, p={p:.3f}")

    rtt = read_csv(RTT_LOG)
    if rtt:
        r = sorted(float(x["rtt_ms"]) for x in rtt)
        proc = [float(x["sonicpi_proc_ms"]) for x in rtt]
        p95 = r[max(int(len(r) * 0.95) - 1, 0)]
        print(f"\n[입력 → Sonic Pi 반영 완료 → 응답 왕복 지연] n={len(r)}")
        print(f"  평균 {statistics.mean(r):.3f} ms | 중앙값 {statistics.median(r):.3f} ms"
              f" | P95 {p95:.3f} ms | 최소 {r[0]:.3f} ms | 최대 {r[-1]:.3f} ms")
        print(f"  (그중 Sonic Pi 내부 처리: 평균 {statistics.mean(proc):.3f} ms)")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "manual"
    {"auto": run_auto, "stats": run_stats}.get(mode, run_manual)()
