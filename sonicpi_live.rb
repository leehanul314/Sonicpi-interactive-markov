# 속도는 파이썬이 OSC(/speed)로 알려줌. 파일·버퍼를 고칠 필요 없음
#   평소/시연: 1배속(72bpm, 64마디)  /  auto_sender_live.py 실행 중: 9배속(700마디)
use_bpm 72
set :speed, 1
use_random_seed Time.now.to_i

# ==================================================================
# [수정 1] 검증 로그를 받을 파이썬 모니터 주소 (새로 추가)
# ==================================================================
PY_HOST = "127.0.0.1"
PY_PORT = 5005

# [수정 2] :Ionian → :ionian (Sonic Pi 스케일 이름은 소문자)
mode_options = [:ionian, :dorian, :phrygian, :lydian, :mixolydian, :aeolian, :locrian]
chosen_mode = mode_options.choose
root_note = :c4
$total_bars = 64

base_scale = scale(root_note, chosen_mode)
modal_tones = base_scale[0..6]

define :modal_chord_stack do |scale_arr, degree_idx|
  i = degree_idx % 7
  [scale_arr[i], scale_arr[(i + 2) % 7], scale_arr[(i + 4) % 7], scale_arr[(i + 6) % 7]]
end

$hierarchical_chords = 7.times.map do |i|
  [
    [[modal_tones[i], modal_tones[(i+2)%7], modal_tones[(i+4)%7]], "#{chosen_mode.capitalize} St #{i}", 3],
    [modal_chord_stack(modal_tones, i), "#{chosen_mode.capitalize} St #{i} 7th", 5],
    [modal_chord_stack(modal_tones, (i+3)%7), "Interweave", 2]
  ]
end

$cadence_options_periodic = [
  [modal_chord_stack(modal_tones, 0), "Resolution"],
  [modal_chord_stack(modal_tones, 4), "Half Cadence"],
  [modal_chord_stack(modal_tones, 3), "Deceptive Cadence"]
]
$cadence_matrix_periodic = [60, 30, 10]

$cadence_options_final = [
  [modal_chord_stack(modal_tones, 0), "Resolution"],
  [modal_chord_stack(modal_tones, 4), "Half Cadence"]
]
$cadence_matrix_final = [70, 30]

cadence_prep_chord = modal_chord_stack(modal_tones, 4)
$durations = [0.25, 0.5, 0.75, 1.0, 1.5, 2.0]
$accompaniment_patterns = [[:root_only, 4.0], [:arpeggio_up, 0.5], [:arpeggio_down, 0.5], [:block_chord, 2.0], [:syncopation, 1.0], [:spread_chord, 4.0]]

$chord_matrix = [[2,5,2,5,3,3,5],[4,2,5,4,3,3,4],[3,4,2,5,5,3,3],[5,3,4,2,5,4,2],[4,3,4,5,2,5,2],[3,3,3,4,5,2,5],[6,3,3,3,3,5,2]]
$duration_matrix = [[3,4,4,3,2,2],[4,3,3,4,3,2],[4,3,3,3,4,3],[3,4,3,3,3,4],[2,3,4,3,3,3],[2,2,3,4,3,3]]
$pattern_matrix = [[2,5,3,4,2,3],[3,2,5,3,4,2],[2,4,2,4,3,4],[3,4,3,2,4,3],[2,3,4,3,2,5],[5,2,3,2,4,2]]

define :get_markov_next_with_log do |curr, matrix, label|
  if rand < 0.10
    ch = rand(matrix.length)
    puts "  [#{label}] Mutation: #{ch}"
    return ch
  end
  w = matrix[curr]; tot = w.sum.to_f; pick = rand(tot); sum = 0; res = 0
  w.each_with_index { |val, i| sum += val; if pick < sum; res = i; break; end }
  puts "  [#{label}] W:#{w} | ΣP:#{tot.to_i} | Pick:#{pick.round(2)} -> #{res}"
  res
end

define :get_periodic_cadence do
  w = $cadence_matrix_periodic; tot = w.sum.to_f; pick = rand(tot); sum = 0; res = 0
  w.each_with_index { |val, i| sum += val; if pick < sum; res = i; break; end }
  puts "  [Periodic Cadence] W:#{w} | ΣP:#{tot.to_i} | Pick:#{pick.round(2)} -> #{res}"
  osc_send PY_HOST, PY_PORT, "/cadence", "periodic", res   # [수정 5] 종지 선택 기록
  res
end

define :get_final_cadence do
  w = $cadence_matrix_final; tot = w.sum.to_f; pick = rand(tot); sum = 0; res = 0
  w.each_with_index { |val, i| sum += val; if pick < sum; res = i; break; end }
  puts "  [Final Cadence] W:#{w} | ΣP:#{tot.to_i} | Pick:#{pick.round(2)} -> #{res}"
  osc_send PY_HOST, PY_PORT, "/cadence", "final", res      # [수정 5] 종지 선택 기록
  res
end

define :pick_sub_chord do |deg|
  opts = $hierarchical_chords[deg]; w = opts.map { |o| o[2] }; tot = w.sum.to_f; pick = rand(tot); sum = 0; res = opts[0]
  opts.each { |o| sum += o[2]; if pick < sum; res = o; break; end }
  puts "  [SubChord] Deg:#{deg} | W:#{w} | ΣP:#{tot.to_i} | Pick:#{pick.round(2)} -> #{res[1]}"
  [res[0], res[1]]
end

# ==================================================================
# [수정 7] 마르코프 전이 1회 (마디 진행과 외부 입력 트리거가 함께 사용)
#   source: "bar" = 마디가 넘어가서 일어난 전이 / "input" = 외부 입력이 일으킨 전이
#   어디로 갈지는 오직 가중치 행렬이 결정함
# ==================================================================
define :markov_step do |source|
  prev_c = $c_idx; prev_d = $d_idx; prev_p = $p_idx
  $c_idx = get_markov_next_with_log(prev_c, $chord_matrix, "Harmonic")
  $d_idx = get_markov_next_with_log(prev_d, $duration_matrix, "Duration")
  $p_idx = get_markov_next_with_log(prev_p, $pattern_matrix, "Pattern")
  osc_send PY_HOST, PY_PORT, "/transition", "chord", prev_c, $c_idx, source
  osc_send PY_HOST, PY_PORT, "/transition", "duration", prev_d, $d_idx, source
  osc_send PY_HOST, PY_PORT, "/transition", "pattern", prev_p, $p_idx, source
  res = pick_sub_chord($c_idx)
  set :current_chord, res[0]; set :current_chord_name, res[1]
  set :current_duration, $durations[$d_idx]; set :current_pattern, $accompaniment_patterns[$p_idx]
  res
end

$c_idx = 0; $d_idx = 3; $p_idx = 0
init_res = pick_sub_chord($c_idx)
set :current_chord, init_res[0]
set :current_chord_name, init_res[1]
set :current_duration, $durations[$d_idx]
set :current_pattern, $accompaniment_patterns[$p_idx]
set :is_playing, true
set :in_cadence, false

$selected_cadence_idx = get_periodic_cadence()
$active_cadence_options = $cadence_options_periodic

puts "모달 연주 시작! (Key: #{root_note} | Mode: #{chosen_mode})"

# ==================================================================
# [수정 6] 속도 변경 수신 (새로 추가)
#   auto_sender_live.py가 시작할 때 /speed 9, 끝날 때 /speed 1 을 보냄
# ==================================================================
live_loop :speed_listener do
  use_real_time
  d = sync "/osc*/speed"
  sp = [d[0].to_i, 1].max
  set :speed, sp
  $total_bars = (sp > 1 ? 700 : 64)
  puts "[속도 변경] x#{sp} (#{72 * sp} bpm, 총 #{$total_bars}마디)"
end

live_loop :osc_interrupt_listener do
  use_real_time
  stop unless get(:is_playing)

  data = sync "/osc*/number"

  # --- 순수 데이터 처리 시작점 ---
  t_start = Time.now.to_f

  raw_val = data[0].to_f
  int_val = raw_val.abs.to_i

  # ================================================================
  # [수정 7] 외부 입력 = 전이 트리거
  #   입력이 오면 그 즉시 마르코프 전이를 한 번 일으킴 (어디로 갈지는 가중치가 결정)
  #   단, 종지 준비·해결 마디에서는 종지 구조를 지키기 위해 전이를 보류함
  # ================================================================
  if get(:in_cadence)
    accepted = 0
    res = [nil, "(종지 구간: 전이 보류)"]
  else
    accepted = 1
    res = markov_step("input")
  end

  # --- 순수 데이터 처리 종료점 ---
  t_end = Time.now.to_f
  processing_latency_ms = (t_end - t_start) * 1000

  # [수정 3] 처리가 끝나면 즉시 파이썬에 '반영 완료' 응답 (왕복 지연 측정용)
  if data.length > 1
    osc_send PY_HOST, PY_PORT, "/ack", data[1], processing_latency_ms, $c_idx, $d_idx, $p_idx, accepted
  end

  puts "--------------------------------------------------"
  puts "[순수 데이터 처리 레이턴시]: #{processing_latency_ms.round(3)} ms"
  puts "[OSC 입력 트리거] Raw: #{raw_val} -> 정수화: #{int_val}"
  puts " - 방: [#{$c_idx}] | 화성: #{res[1]} | 패턴: #{$accompaniment_patterns[$p_idx][0]}"
  puts "--------------------------------------------------"
end

live_loop :main_sequence_controller do
  bar = 0
  while bar < $total_bars && get(:is_playing)
    bar += 1
    use_bpm 72 * get(:speed)   # [수정 6] 마디마다 현재 속도 반영
    # [수정 7] 종지 준비·해결 마디인지 표시 (이 마디 동안은 입력 전이 보류)
    set :in_cadence, (bar >= $total_bars - 1 || bar % 8 == 7 || bar % 8 == 0)
    if bar == $total_bars - 1
      set :current_chord, cadence_prep_chord; set :current_duration, 2.0; set :current_pattern, [:block_chord, 2.0]
      $selected_cadence_idx = get_final_cadence(); $active_cadence_options = $cadence_options_final
      puts "[Bar #{bar}/#{$total_bars}] Final Prep (V)"
    elsif bar == $total_bars
      cad = $active_cadence_options[$selected_cadence_idx]
      set :current_chord, cad[0]; set :current_duration, 2.0; set :current_pattern, [:spread_chord, 4.0]
      puts "[Bar #{bar}/#{$total_bars}] Final Resolution: #{cad[1]}"
    elsif bar % 8 == 7
      set :current_chord, cadence_prep_chord; set :current_duration, 2.0; set :current_pattern, [:block_chord, 2.0]
      $selected_cadence_idx = get_periodic_cadence(); $active_cadence_options = $cadence_options_periodic
      puts "[Bar #{bar}/#{$total_bars}] 8-Bar Prep (V)"
    elsif bar % 8 == 0
      cad = $active_cadence_options[$selected_cadence_idx]
      set :current_chord, cad[0]; set :current_duration, 2.0; set :current_pattern, [:spread_chord, 4.0]
      puts "[Bar #{bar}/#{$total_bars}] 8-Bar Resolution: #{cad[1]}"
    else
      # [수정 4·7] 마디가 넘어갈 때의 전이 (기록은 markov_step 안에서 전송)
      markov_step("bar")
    end
    sleep 4.0
  end
  set :is_playing, false; clear; puts "연주 종료"; stop
end

live_loop :piano_melody do
  stop unless get(:is_playing)
  use_bpm 72 * get(:speed)   # [수정 6]
  curr_c = get(:current_chord); dur = get(:current_duration); use_synth :piano
  [2, 3, 4].choose.times do
    break unless get(:is_playing)
    rel = [dur * 2.5, 1.5].max
    play curr_c.choose, sustain: rel * 0.6, release: rel, amp: rrand(0.5, 0.9), pan: rrand(-0.4, 0.4)
    sleep dur
  end
end

live_loop :piano_accompaniment do
  stop unless get(:is_playing)
  use_bpm 72 * get(:speed)   # [수정 6]
  curr_c = get(:current_chord); pat_type = get(:current_pattern)[0]; use_synth :piano
  case pat_type
  when :root_only
    play curr_c[0] - 24, sustain: 3.5, release: 4.5, amp: 0.6
    play curr_c, sustain: 3.0, release: 4.0, amp: 0.5
    sleep 4.0
  when :arpeggio_up
    8.times { |i| break unless get(:is_playing); play curr_c[i % curr_c.length] - 12, sustain: 0.6, release: 1.2, amp: rrand(0.4, 0.7); sleep 0.5 }
  when :arpeggio_down
    8.times { |i| break unless get(:is_playing); play curr_c[(curr_c.length - 1 - (i % curr_c.length))] - 12, sustain: 0.6, release: 1.2, amp: rrand(0.5, 0.8); sleep 0.5 }
  when :block_chord
    2.times { break unless get(:is_playing); play curr_c[0] - 24, sustain: 2.0, release: 3.0, amp: 0.6; play curr_c.map { |n| n - 12 }, sustain: 2.0, release: 3.0, amp: 0.7; sleep 2.0 }
  when :syncopation
    break unless get(:is_playing); play curr_c[0] - 24, sustain: 1.2, release: 2.2, amp: 0.7; sleep 2.0
    break unless get(:is_playing); play curr_c[1] - 24, sustain: 1.2, release: 2.2, amp: 0.7; sleep 2.0
  when :spread_chord
    play curr_c[0] - 24, sustain: 4.0, release: 5.0, amp: 0.5
    play curr_c[1] - 12, sustain: 4.0, release: 5.0, amp: 0.6
    play curr_c[2], sustain: 4.0, release: 5.0, amp: 0.5
    sleep 4.0
  end
end
