"""
auto_sender_live.py — 실제 연주 중 자동 입력 + Sonic Pi 실측 데이터 수집 + 통계 리포트

기존 auto_sender.py와 같은 방식으로 '실행만 하면 끝까지 자동'으로 돌아감.
차이점: 통계를 파이썬이 혼자 뽑은 난수가 아니라, Sonic Pi가 실제로 고른 전이로 계산함.

사용법
  1) Sonic Pi에서 run_file로 sonicpi_live.rb 실행 (속도는 이 스크립트가 자동 전환)
  2) python3 auto_sender_live.py        (9배속, 기본)
     python3 auto_sender_live.py 1      (실제 속도)
     python3 auto_sender_live.py 9 1000 (9배속, 전이 1000회)
  3) 세 매트릭스 모두 500회 전이가 모이면 자동 종료 후 리포트 출력 (9배속 기준 약 5분)
"""
import csv
import sys
import math
import random
import statistics
import threading
import time
from collections import Counter
from datetime import datetime

from pythonosc import dispatcher, osc_server, udp_client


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

# --- [설정 구간] ---
IP = "127.0.0.1"
SEND_PORT = 4560       # 소닉파이 OSC 포트
LISTEN_PORT = 5005     # 소닉파이 -> 파이썬 응답 포트
TOTAL_TESTS = int(sys.argv[2]) if len(sys.argv) > 2 else 500   # 매트릭스별 목표 전이 횟수
SPEED = int(sys.argv[1]) if len(sys.argv) > 1 else 9   # 검증 배속 (기본 9). 소닉파이에 자동 전달
SEND_INTERVAL = 4.0 / SPEED   # 외부 입력 간격(초). 실제 속도 기준 4초
MUTATION = 0.10        # 소닉파이 코드의 무작위 전이 확률
STALL_LIMIT = 30       # 이 시간(초) 동안 전이가 안 오면 연주가 끝난 것으로 보고 종료

chord_matrix = [
    [2, 5, 2, 5, 3, 3, 5],
    [4, 2, 5, 4, 3, 3, 4],
    [3, 4, 2, 5, 5, 3, 3],
    [5, 3, 4, 2, 5, 4, 2],
    [4, 3, 4, 5, 2, 5, 2],
    [3, 3, 3, 4, 5, 2, 5],
    [6, 3, 3, 3, 3, 5, 2],
]
duration_matrix = [
    [3, 4, 4, 3, 2, 2],
    [4, 3, 3, 4, 3, 2],
    [4, 3, 3, 3, 4, 3],
    [3, 4, 3, 3, 3, 4],
    [2, 3, 4, 3, 3, 3],
    [2, 2, 3, 4, 3, 3],
]
pattern_matrix = [
    [2, 5, 3, 4, 2, 3],
    [3, 2, 5, 3, 4, 2],
    [2, 4, 2, 4, 3, 4],
    [3, 4, 3, 2, 4, 3],
    [2, 3, 4, 3, 2, 5],
    [5, 2, 3, 2, 4, 2],
]
MATRICES = {"chord": chord_matrix, "duration": duration_matrix, "pattern": pattern_matrix}
KOR = {"chord": "화성", "duration": "음표 길이", "pattern": "반주 형태"}
CADENCE = {"periodic": [60, 30, 10], "final": [70, 30]}

stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
lock = threading.Lock()
pending = {}                                   # 메시지 번호 -> (보낸 시각, 값)
counts = {k: Counter() for k in MATRICES}      # (이전, 다음) -> 횟수
totals = Counter()
sources = Counter()                            # "bar" / "input" 별 전이 수 (화성 기준)
accepted_n = Counter()                         # 입력 처리 결과: 1 = 전이 발생, 0 = 종지 구간 보류
cadence = {k: Counter() for k in CADENCE}
rtt_records, proc_records = [], []
last_transition = [time.time()]

trans_f = open(f"transitions_{stamp}.csv", "w", newline="", encoding="utf-8")
trans_w = csv.writer(trans_f)
trans_w.writerow(["time", "kind", "prev", "next", "source"])
rtt_f = open(f"rtt_{stamp}.csv", "w", newline="", encoding="utf-8")
rtt_w = csv.writer(rtt_f)
rtt_w.writerow(["time", "raw", "rtt_ms", "sonicpi_proc_ms", "chord", "duration", "pattern", "triggered"])


# --- 소닉파이에서 오는 메시지 처리 ---
def on_transition(_addr, kind, prev, nxt, source="bar", *_):
    kind, source = str(kind), str(source)
    with lock:
        counts[kind][(int(prev), int(nxt))] += 1
        totals[kind] += 1
        if kind == "chord":
            sources[source] += 1
        trans_w.writerow([f"{time.time():.3f}", kind, int(prev), int(nxt), source])
        last_transition[0] = time.time()


def on_cadence(_addr, kind, choice):
    with lock:
        cadence[str(kind)][int(choice)] += 1


def on_ack(_addr, msg_id, proc_ms, c, d, p, accepted=1, *_):
    t1 = time.perf_counter()
    with lock:
        item = pending.pop(int(msg_id), None)
        if item is None:
            return
        t0, raw = item
        rtt = (t1 - t0) * 1000
        rtt_records.append(rtt)
        proc_records.append(float(proc_ms))
        accepted_n[int(accepted)] += 1
        rtt_w.writerow([f"{time.time():.3f}", raw, f"{rtt:.4f}", f"{float(proc_ms):.4f}",
                        int(c), int(d), int(p), int(accepted)])


disp = dispatcher.Dispatcher()
disp.map("/transition", on_transition)
disp.map("/cadence", on_cadence)
disp.map("/ack", on_ack)
server = osc_server.ThreadingOSCUDPServer((IP, LISTEN_PORT), disp)
threading.Thread(target=server.serve_forever, daemon=True).start()
client = udp_client.SimpleUDPClient(IP, SEND_PORT)
client.send_message("/speed", SPEED)   # 소닉파이 속도를 SPEED배로 전환

# 마디당 전이 ≈ 0.75(마디 진행) + 0.75 × (마디 길이 / 입력 간격)(입력 트리거)
bar_sec = 60 / (72 * SPEED) * 4
est_min = TOTAL_TESTS / (0.75 * (1 + bar_sec / SEND_INTERVAL)) * bar_sec / 60
print("=" * 70)
print(f"🎵 [실측 검증] 자동 입력 전송 + 소닉파이 실제 전이 수집 시작")
print(f"   목표: 매트릭스별 {TOTAL_TESTS}회 전이 | {SPEED}배속 | 입력 간격 {SEND_INTERVAL:.2f}초 | 예상 약 {est_min:.0f}분")
print("=" * 70)

# --- 메인 루프: 목표 전이 수가 모일 때까지 자동 입력 ---
msg_id = 0
try:
    while min(totals[k] for k in MATRICES) < TOTAL_TESTS:
        msg_id += 1
        raw_val = float(random.randint(0, 100))
        with lock:
            pending[msg_id] = (time.perf_counter(), raw_val)
        client.send_message("/number", [raw_val, msg_id])

        time.sleep(SEND_INTERVAL)

        with lock:
            last_rtt = rtt_records[-1] if rtt_records else float("nan")
            prog = " | ".join(f"{KOR[k]} {min(totals[k], TOTAL_TESTS)}/{TOTAL_TESTS}" for k in MATRICES)
        print(f"[입력 {msg_id:4d}] Raw: {raw_val:5.1f} | 왕복: {last_rtt:7.3f} ms | 수집 → {prog}")

        if time.time() - last_transition[0] > STALL_LIMIT:
            print(f"\n⚠ {STALL_LIMIT}초 동안 전이가 들어오지 않았습니다. 소닉파이 연주가 끝났거나 멈췄습니다.")
            print("   소닉파이에서 Stop → Run 후 이 스크립트를 다시 실행하세요.")
            break
except KeyboardInterrupt:
    print("\n사용자가 중단했습니다. 지금까지 모인 데이터로 리포트를 출력합니다.")

client.send_message("/speed", 1)   # 소닉파이를 원래 속도로 복귀
time.sleep(1.0)
server.shutdown()
trans_f.close()
rtt_f.close()

# --- 최종 종합 통계 리포트 ---
print("\n" + "=" * 70)
print("📊 [최종 종합 통계 결과 리포트 (소닉파이 실측)]")
print("=" * 70)

if rtt_records:
    r = sorted(rtt_records)
    p95 = r[max(int(len(r) * 0.95) - 1, 0)]
    print(f"1. 입력 → 소닉파이 반영 완료 → 응답 왕복 지연 (n={len(r)}, 무응답 {len(pending)})")
    print(f"   - 평균 {statistics.mean(r):.4f} ms | 중앙값 {statistics.median(r):.4f} ms | P95 {p95:.4f} ms")
    print(f"   - 최소 {r[0]:.4f} ms | 최대 {r[-1]:.4f} ms")
    print(f"   - 그중 소닉파이 내부 처리 평균 {statistics.mean(proc_records):.4f} ms")
    print(f"   - 입력 처리 결과: 전이 발생 {accepted_n[1]}건 | 종지 구간이라 보류 {accepted_n[0]}건")
    print(f"   - 화성 전이 출처: 마디 진행 {sources['bar']}회 | 외부 입력 트리거 {sources['input']}회")

results = []
for kind, matrix in MATRICES.items():
    n = len(matrix)
    for s, row in enumerate(matrix):
        obs = [counts[kind][(s, j)] for j in range(n)]
        N = sum(obs)
        if N == 0:
            results.append((kind, s, 0, None, n - 1, None, 0))
            continue
        probs = [(1 - MUTATION) * w / sum(row) + MUTATION / n for w in row]
        exp = [N * p for p in probs]
        stat, p = chisquare(obs, exp)
        results.append((kind, s, N, stat, n - 1, p, min(exp)))
tested = [x for x in results if x[5] is not None]
alpha = 0.05 / max(len(tested), 1)

print(f"\n2. 출발 상태별 카이제곱 적합도 검정 (뮤테이션 {MUTATION:.0%} 반영, Bonferroni α = {alpha:.4f})")
for kind in MATRICES:
    print(f"\n   [{KOR[kind]}] 총 {totals[kind]}회 전이")
    print("     출발상태, N, χ², df, p")
    for k, s, N, stat, df, p, min_e in results:
        if k != kind:
            continue
        if p is None:
            print(f"     State {s}, 0, -, {df}, -  (방문 없음)")
            continue
        note = "  ← 유의" if p < alpha else ""
        if min_e < 5:
            note += "  (기대 5 미만 칸 있음)"
        print(f"     State {s}, {N}, {stat:.2f}, {df}, {p:.3f}{note}")

print("\n3. 종지 선택 검정")
for kind, w in CADENCE.items():
    obs = [cadence[kind][i] for i in range(len(w))]
    N = sum(obs)
    if N == 0:
        continue
    exp = [N * x / sum(w) for x in w]
    stat, p = chisquare(obs, exp)
    name = "8마디 종지" if kind == "periodic" else "최종 종지"
    print(f"   {name}: N={N}, 관측 {obs}, 기대 {[round(e, 1) for e in exp]}, χ²={stat:.2f}, p={p:.3f}")

print("\n원본 데이터:", f"transitions_{stamp}.csv,", f"rtt_{stamp}.csv")
print("=" * 70)
print("✨ 소닉파이 실측 검증 완료!")
