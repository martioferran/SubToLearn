#!/usr/bin/env python3
"""
Japanese-Spanish Dual Subtitles - Pure Time-Based Alignment
Simple, robust time-based alignment:
- For each Japanese subtitle, finds Spanish subtitles that overlap in time
- Uses overlap percentage to determine best match
- Combines multiple Spanish blocks when they all overlap
- Fallback to nearest Spanish block when no overlap exists
- No semantic analysis - purely timestamp-based matching
Fast, reliable, and works for any movie.
"""

import re, json, sys, subprocess, os, math, shutil, tempfile
from datetime import timedelta
from pathlib import Path
import argparse
try:
    from fugashi import Tagger
    jp_tagger = Tagger()
    HAS_FUGASHI = True
except ImportError:
    jp_tagger = None
    HAS_FUGASHI = False

def read_text_with_fallback(path):
    for enc in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            with open(path,'r',encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    with open(path,'rb') as f:
        return f.read().decode('utf-8', errors='replace')

def parse_srt_time(t):
    h,m,s_ms=t.split(':');s,ms=s_ms.split(',')
    return timedelta(hours=int(h),minutes=int(m),seconds=int(s),milliseconds=int(ms))

def format_ass_time(td):
    ts=int(td.total_seconds());h=ts//3600;m=(ts%3600)//60;s=ts%60;cs=td.microseconds//10000
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

def parse_srt_file(fp):
    print(f"  Reading: {fp}")
    content=read_text_with_fallback(fp)
    blocks=re.split(r'\n\n+',content.strip());subs=[]
    for block in blocks:
        lines=block.strip().split('\n')
        if len(lines)>=3:
            try:
                timing=lines[1];text='\n'.join(lines[2:])
                start_str,end_str=timing.split(' --> ')
                subs.append({'start':parse_srt_time(start_str.strip()),'end':parse_srt_time(end_str.strip()),'text':text})
            except: continue
    print(f"    ✓ {len(subs)} subtitles");return subs

def contains_japanese(text):
    return bool(re.search(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uF900-\uFAFF]', text))
SPANISH_WORD_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", flags=re.UNICODE)
SPANISH_LETTER_RE = re.compile(r"[^\W\d_]", flags=re.UNICODE)

def has_spanish_letters(text):
    return bool(SPANISH_LETTER_RE.search(text))

def is_symbol_only(text):
    return bool(text.strip()) and not SPANISH_LETTER_RE.search(text)

def tokenize_spanish_with_seps(text):
    pattern = re.compile(r"\r\n|\n|[^\W_]+(?:'[^\W_]+)?|[^\w\s]|\s+", flags=re.UNICODE)
    tokens = []
    words = []
    for m in pattern.finditer(text):
        tok = m.group(0)
        is_word = bool(SPANISH_WORD_RE.fullmatch(tok))
        tokens.append({'text': tok, 'is_word': is_word})
        if is_word:
            words.append(tok)
    return tokens, words

def tokenize_japanese_words(text):
    if not text.strip():
        return []
    if HAS_FUGASHI:
        return [w.surface for w in jp_tagger(text) if w.surface.strip()]
    # Fallback: no proper tokenization
    return [text.strip()]

def interleave_words_with_seps(text, words):
    tokens = []
    pos = 0
    for w in words:
        if not w:
            continue
        idx = text.find(w, pos)
        if idx == -1:
            # Fallback: no reliable interleaving
            return [{'text': w, 'is_word': True} for w in words if w]
        if idx > pos:
            tokens.append({'text': text[pos:idx], 'is_word': False})
        tokens.append({'text': w, 'is_word': True})
        pos = idx + len(w)
    if pos < len(text):
        tokens.append({'text': text[pos:], 'is_word': False})
    return tokens

def tokenize_japanese_with_seps(text):
    words = tokenize_japanese_words(text)
    tokens = interleave_words_with_seps(text, words)
    return tokens, words

def romanize_tokens(tokens, conv):
    if not conv:
        return tokens
    out = []
    for t in tokens:
        if t['is_word'] and contains_japanese(t['text']):
            out.append({'text': conv(t['text']), 'is_word': True})
        else:
            out.append(t)
    return out
# ============================================================================
# PURE TIME-BASED ALIGNMENT
# ============================================================================

def calculate_overlap(jp_sub, es_sub):
    """Calculate time overlap duration and percentage"""
    jp_start = jp_sub['start'].total_seconds()
    jp_end = jp_sub['end'].total_seconds()
    es_start = es_sub['start'].total_seconds()
    es_end = es_sub['end'].total_seconds()
    
    overlap_start = max(jp_start, es_start)
    overlap_end = min(jp_end, es_end)
    overlap_duration = max(0, overlap_end - overlap_start)
    
    jp_duration = jp_end - jp_start
    overlap_percentage = (overlap_duration / jp_duration * 100) if jp_duration > 0 else 0
    
    return overlap_duration, overlap_percentage

def monotonic_time_alignment(es_subs, jp_subs):
    """
    Monotonic alignment: each ES cue maps to a JP cue with non-decreasing indices.
    Cost is based on time distance with overlap preference.
    """
    n_es = len(es_subs)
    n_jp = len(jp_subs)
    if n_es == 0 or n_jp == 0:
        return []

    # Precompute midpoints for speed
    es_mid = [(s['start'].total_seconds() + s['end'].total_seconds()) / 2 for s in es_subs]
    jp_mid = [(s['start'].total_seconds() + s['end'].total_seconds()) / 2 for s in jp_subs]

    def cost(i, j):
        # Base time distance
        base = abs(es_mid[i] - jp_mid[j])
        # Overlap bonus
        overlap_dur, overlap_pct = calculate_overlap(jp_subs[j], es_subs[i])
        overlap_bonus = 1.5 * (overlap_pct / 100.0) if overlap_dur > 0 else 0.0
        # Penalty for no overlap
        no_overlap_penalty = 1.0 if overlap_dur == 0 else 0.0
        return base + no_overlap_penalty - overlap_bonus

    # DP with prefix minima
    dp_prev = [0.0] * n_jp
    backptr = [[0] * n_jp for _ in range(n_es)]

    for j in range(n_jp):
        dp_prev[j] = cost(0, j)
        backptr[0][j] = -1

    for i in range(1, n_es):
        dp_cur = [0.0] * n_jp
        best_val = dp_prev[0]
        best_idx = 0
        dp_cur[0] = best_val + cost(i, 0)
        backptr[i][0] = 0
        for j in range(1, n_jp):
            if dp_prev[j] < best_val:
                best_val = dp_prev[j]
                best_idx = j
            dp_cur[j] = best_val + cost(i, j)
            backptr[i][j] = best_idx
        dp_prev = dp_cur

    # End at the minimal cost in last row
    end_j = min(range(n_jp), key=lambda j: dp_prev[j])
    mapping = [0] * n_es
    j = end_j
    for i in range(n_es - 1, -1, -1):
        mapping[i] = j
        j = backptr[i][j]
        if j < 0:
            break
    return mapping

def match_subtitles(jp_subs, es_subs):
    """
    Pure time-based alignment using overlap matching
    Monotonic alignment:
    - Map each Spanish cue to a Japanese cue (non-decreasing indices)
    - For each Japanese cue:
      - Use a strong overlap match when available
      - Combine short, contiguous Spanish cues when appropriate
      - Otherwise use the best available overlap
    """
    print("\n[2/7] Time-based alignment...")
    n1 = len(jp_subs)
    n2 = len(es_subs)
    if n1 == 0:
        return []
    print(f"  Japanese: {n1} blocks")
    print(f"  Spanish: {n2} blocks")
    print(f"  Ratio: {n2/n1:.2f}")
    if n2 == 0:
        return [{'start': s['start'], 'end': s['end'], 'text1': s['text'], 'text2': ''}
                for s in jp_subs]
    # Monotonic assignment
    assigned = [[] for _ in range(n1)]
    mapping = monotonic_time_alignment(es_subs, jp_subs)
    for es_idx, jp_idx in enumerate(mapping):
        es_sub = es_subs[es_idx]
        es_is_symbol = is_symbol_only(es_sub['text'])
        if es_is_symbol and contains_japanese(jp_subs[jp_idx]['text']):
            continue
        assigned[jp_idx].append(es_sub)
        # Reuse ES cue for adjacent JP cues if it overlaps them
        for adj in (jp_idx - 1, jp_idx + 1):
            if 0 <= adj < n1:
                overlap_dur, _ = calculate_overlap(jp_subs[adj], es_sub)
                if overlap_dur > 0:
                    if es_is_symbol and contains_japanese(jp_subs[adj]['text']):
                        continue
                    if es_sub not in assigned[adj]:
                        assigned[adj].append(es_sub)
    STRONG_OVERLAP_THRESHOLD = 50  # % overlap for strong match
    WEAK_OVERLAP_THRESHOLD = 20    # % overlap to still consider
    COMBINE_MAX_COUNT = 3
    COMBINE_MAX_GAP = 0.35  # seconds
    COMBINE_MAX_DUR = 2.8   # seconds per ES cue
    COMBINE_MAX_CHARS = 120
    aligned_pairs = []
    for i, jp_sub in enumerate(jp_subs):
        candidates = []
        for es_sub in assigned[i]:
            overlap_dur, overlap_pct = calculate_overlap(jp_sub, es_sub)
            candidates.append({
                'es_sub': es_sub,
                'overlap_dur': overlap_dur,
                'overlap_pct': overlap_pct
            })
        es_text = ""
        if candidates:
            candidates_time = sorted(candidates, key=lambda x: x['es_sub']['start'])
            candidates_overlap = sorted(candidates, key=lambda x: x['overlap_pct'], reverse=True)
            if candidates_overlap[0]['overlap_pct'] >= STRONG_OVERLAP_THRESHOLD:
                es_text = candidates_overlap[0]['es_sub']['text']
            else:
                # Try combining short, contiguous cues
                combo = []
                total_chars = 0
                prev_end = None
                for c in candidates_time:
                    es = c['es_sub']
                    dur = (es['end'] - es['start']).total_seconds()
                    gap_ok = True
                    if prev_end is not None:
                        gap = es['start'].total_seconds() - prev_end
                        gap_ok = gap <= COMBINE_MAX_GAP
                    if dur <= COMBINE_MAX_DUR and gap_ok and len(combo) < COMBINE_MAX_COUNT:
                        combo.append(es['text'].strip())
                        total_chars += len(es['text'])
                        prev_end = es['end'].total_seconds()
                    else:
                        break
                if len(combo) >= 2 and total_chars <= COMBINE_MAX_CHARS:
                    es_text = ' '.join([t for t in combo if t])

                else:
                    top_candidates = [c for c in candidates_overlap if c['overlap_pct'] >= WEAK_OVERLAP_THRESHOLD]
                    if not top_candidates:
                        top_candidates = [candidates_overlap[0]]
                    es_text = top_candidates[0]['es_sub']['text']
        else:
            es_text = ""
        aligned_pairs.append({
            'start': jp_sub['start'],
            'end': jp_sub['end'],
            'text1': jp_sub['text'],  # Japanese
            'text2': es_text  # Spanish
        })
    print(f"  OK {len(aligned_pairs)} aligned pairs")
    return aligned_pairs

def calc_subs_for_duration(pairs, dur):
    if dur is None:
        return None
    needed = 0
    for p in pairs:
        if p['start'].total_seconds() < dur:
            needed += 1
        else:
            break
    return needed

def get_cache(cache_path):
    if os.path.exists(cache_path):
        with open(cache_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {}

def save_cache(cache_path, cache):
    with open(cache_path, 'w', encoding='utf-8') as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)

def get_alignment(jp_words, es_words, aligner, cache):
    if not jp_words or not es_words:
        return []
    key = f"{' '.join(jp_words)}||{' '.join(es_words)}"
    if key in cache:
        return cache[key]
    try:
        aligns = aligner.get_word_aligns(jp_words, es_words)
        pairs = sorted(list(aligns.get("itermax", [])))
        cache[key] = pairs
        return pairs
    except Exception as e:
        print()
        print(f"      Warning: Alignment failed: {e}")
        return []

def gen_colors(n):
    c=['&H0000FFFF','&H0000FF7F','&H00FF7F00','&H00FF00FF','&H00FF0000','&H007FFF00','&H00FF007F','&H007F00FF','&H0000FF00','&H00FFFF00']
    while len(c)<n: c.extend(c)
    return c[:n]

def build_color_maps(pairs, colors):
    jp_colors = {}
    es_colors = {}
    for i, (j_idx, e_idx) in enumerate(pairs):
        c = colors[i % len(colors)]
        if j_idx not in jp_colors:
            jp_colors[j_idx] = c
        if e_idx not in es_colors:
            es_colors[e_idx] = c
    return jp_colors, es_colors

def render_tokens(tokens, word_colors, space_between_words=False):
    out = []
    word_idx = 0
    need_space = False
    for t in tokens:
        if t['is_word']:
            if space_between_words and need_space:
                out.append(' ')
            c = word_colors.get(word_idx)
            if c:
                tag_start = '{\\c' + c + '}'
                tag_end = '{\\c}'
                out.append(tag_start + t['text'] + tag_end)
            else:
                out.append(t['text'])
            word_idx += 1
            need_space = space_between_words
        else:
            out.append(t['text'])
            if space_between_words:
                if t['text'].strip() == '':
                    need_space = False
                else:
                    # Punctuation/symbols: allow space before next word
                    need_space = True
    # Keep each subtitle on a single line (avoid ASS line breaks)
    return ''.join(out).replace('\r\n', ' ').replace('\n', ' ')

def build_atempo_filters(speed):
    if speed == 1.0:
        return ""
    
    filters = []
    remaining = speed
    
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    
    if remaining != 1.0:
        filters.append(f"atempo={remaining:.6f}")
    
    return ','.join(filters)

def create_ass(pairs, out, max_subs, cache_file, fs, pm, sm, font, speed, romaji, romaji_conv):
    try:
        from simalign import SentenceAligner
    except ImportError:
        print("ERROR: pip install simalign")
        print("Also need: pip install torch transformers")
        sys.exit(1)

    if not HAS_FUGASHI:
        print("ERROR: fugashi not available - install with: pip install fugashi[unidic-lite]")
        sys.exit(1)

    aligner = SentenceAligner(model="xlmr", token_type="bpe", matching_methods="i")
    cp = get_cache(cache_file)

    hdr = f"""[Script Info]
Title: Japanese-Spanish Dual Subtitles
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lang1,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,10,10,{pm},1
Style: Lang2,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,2,1,2,10,10,{sm},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    evs=[];tot=len(pairs) if max_subs is None else min(max_subs,len(pairs))
    print()
    print(f"[4/7] Processing {tot} pairs...")
    for idx,p in enumerate(pairs[:tot]):
        if (idx+1)%10==0 or idx==0:
            prog=int((idx+1)/tot*50);bar='#'*prog+'.'*(50-prog)
            print(f"      [{bar}] {idx+1}/{tot}",end='\r')

        t1 = p['text1'].strip()
        t2 = p['text2'].strip()

        jp_tokens, jp_words = tokenize_japanese_with_seps(t1)
        es_tokens, es_words = tokenize_spanish_with_seps(t2)

        if romaji:
            jp_tokens = romanize_tokens(jp_tokens, romaji_conv)

        pairs_align = get_alignment(jp_words, es_words, aligner, cp)

        if pairs_align:
            cols = gen_colors(max(1, len(pairs_align)))
            jp_colors, es_colors = build_color_maps(pairs_align, cols)
            ec = render_tokens(jp_tokens, jp_colors, space_between_words=romaji)
            sc = render_tokens(es_tokens, es_colors)
        else:
            ec = render_tokens(jp_tokens, {}, space_between_words=romaji)
            sc = render_tokens(es_tokens, {})

        start_sec = p['start'].total_seconds() / speed
        end_sec = p['end'].total_seconds() / speed

        st=format_ass_time(timedelta(seconds=start_sec))
        en=format_ass_time(timedelta(seconds=end_sec))
        evs.append(f"Dialogue: 0,{st},{en},Lang1,,0,0,0,,{ec}")
        evs.append(f"Dialogue: 0,{st},{en},Lang2,,0,0,0,,{sc}")
    print()
    print("      OK Complete!")
    print()
    print("[5/7] Writing ASS...")
    with open(out,'w',encoding='utf-8-sig') as f:
        f.write(hdr)
        for e in evs: f.write(e+'\n')
    print(f"      OK {out}")

    save_cache(cache_file, cp)
    return tot

def create_video(inp,sub,out,dur,spd):
    """Create video with subtitles"""
    print("\n[6/7] Analyzing audio...")
    
    cmd=['ffprobe','-v','error','-show_entries','stream=index,codec_type:stream_tags=language','-of','json',inp]
    result=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    if result.returncode != 0:
        print(f"      ERROR: ffprobe failed: {result.stderr.strip()}")
        return False
    try:
        data=json.loads(result.stdout)
    except Exception:
        print("      ERROR: ffprobe returned invalid JSON")
        return False
    
    audio_streams = [s for s in data.get('streams', []) if s.get('codec_type') == 'audio']
    
    if not audio_streams:
        print("      ERROR: No audio streams found")
        return False
    
    print(f"      ✓ Using first audio stream (a:0)")
    
    print(f"\n[7/7] Creating video...")
    
    cmd=['ffmpeg','-y']
    cmd.extend(['-i',inp,'-f','ass','-i',sub])
    
    if spd!=1.0:
        pts_mult=1.0/spd
        atempo_chain=build_atempo_filters(spd)
        if dur:
            filter_complex=f"[0:v:0]trim=0:{dur},setpts={pts_mult}*(PTS-STARTPTS)[vout];[0:a:0]atrim=0:{dur},asetpts=PTS-STARTPTS,{atempo_chain}[aout]"
        else:
            filter_complex=f"[0:v:0]setpts={pts_mult}*(PTS-STARTPTS)[vout];[0:a:0]asetpts=PTS-STARTPTS,{atempo_chain}[aout]"
        
        cmd.extend(['-filter_complex',filter_complex])
        cmd.extend(['-map','[vout]','-map','[aout]','-map','1:0'])
        cmd.extend(['-c:v','libx264','-crf','23','-preset','medium'])
        cmd.extend(['-c:a','aac','-b:a','192k','-ac','2'])
        cmd.extend(['-c:s','ass'])
        
        if dur:
            print(f"      ✓ Trimming to {dur}s and slowing to {spd}x")
            print(f"      ✓ Output: {dur/spd:.1f}s ({dur/spd/60:.1f}min)")
    else:
        cmd.extend(['-map','0:v:0','-map','0:a:0','-map','1:0'])
        if dur:
            cmd.extend(['-t',str(dur)])
        cmd.extend(['-c','copy'])
        cmd.extend(['-c:s','ass'])
    
    cmd.append(out)
    
    print(f"\n      Command: {' '.join(cmd[:15])}...")
    print(f"\n      Encoding (this takes a few minutes)...\n")
    
    try:
        process=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
        
        for line in process.stdout:
            if 'time=' in line:
                time_match=re.search(r'time=(\d+:\d+:\d+\.\d+)',line)
                if time_match:
                    print(f"      Progress: {time_match.group(1)}", end='\r')
        
        process.wait()
        
        if process.returncode==0:
            print(f"\n\n      ✓ Video created!")
            
            check_cmd=['ffprobe','-v','error','-show_entries','format=duration','-of','default=noprint_wrappers=1:nokey=1',out]
            result=subprocess.run(check_cmd,stdout=subprocess.PIPE,text=True)
            actual_dur=float(result.stdout.strip())
            print(f"      ✓ Duration: {actual_dur:.1f}s ({actual_dur/60:.1f}min)")
            
            audio_check=['ffprobe','-v','error','-select_streams','a:0','-count_packets','-show_entries','stream=nb_read_packets','-of','default=nokey=1:noprint_wrappers=1',out]
            result=subprocess.run(audio_check,stdout=subprocess.PIPE,text=True)
            packets=result.stdout.strip()
            print(f"      ✓ Audio packets: {packets}")
            if int(packets)<100:
                print(f"      ⚠ WARNING: Very few audio packets - audio might not work!")
            
            return True
        else:
            print(f"\n      ✗ Failed")
            return False
            
    except Exception as e:
        print(f"\n      ✗ Error: {e}")
        return False

def main():
    p=argparse.ArgumentParser(description='Japanese-Spanish Dual Subtitles - Pure Time-Based Alignment')
    p.add_argument('jp_srt', help='Japanese subtitle file (raw or synced)')
    p.add_argument('es_srt', help='Spanish subtitle file (will be aligned to Japanese)')
    p.add_argument('out_ass', help='Output ASS subtitle file')
    p.add_argument('inp_video', nargs='?', default=None, help='Input video file (optional, required for ffsubsync or video rendering)')
    p.add_argument('--video', action='store_true', help='Render output video')
    p.add_argument('--no-sync-jp', action='store_true', help='Skip ffsubsync (assume jp_srt is already synced)')
    p.add_argument('--ffsubsync-path', default='ffsubsync', help='Path to ffsubsync executable')
    p.add_argument('--ffsubsync-ref', default='0:1', help='ffsubsync reference stream (e.g. 0:1)')
    p.add_argument('--ffsubsync-out', default=None, help='Output path for synced JP srt')
    p.add_argument('--output-video',default=None)
    p.add_argument('--duration',type=int,default=None,help='Duration in seconds (for testing)')
    p.add_argument('--speed',type=float,default=1.0)
    p.add_argument('--cache',default='alignment_cache.json')
    p.add_argument('--fontsize',type=int,default=42)
    p.add_argument('--primary-margin',type=int,default=130)
    p.add_argument('--secondary-margin',type=int,default=30)
    p.add_argument('--font',default='Noto Sans')
    p.add_argument('--romaji',action='store_true',help='Romanize Japanese text using pykakasi')
    p.add_argument('--romanji',action='store_true',help=argparse.SUPPRESS)
    a=p.parse_args()
    a.romaji = a.romaji or a.romanji
    
    if a.speed <= 0:
        print("ERROR: --speed must be > 0")
        sys.exit(2)
    romaji_conv=None
    if a.romaji:
        try:
            from pykakasi import kakasi
        except ImportError:
            print("ERROR: pip install pykakasi")
            sys.exit(1)
        kks=kakasi()
        def romaji_conv(t):
            parts=kks.convert(t)
            return ''.join([p.get('hepburn','') for p in parts])
    
    sync_jp = not a.no_sync_jp
    needs_video_for_output = a.video

    if (sync_jp or needs_video_for_output) and not a.inp_video:
        print("ERROR: inp_video is required when syncing JP (default) or using --video. Use --no-sync-jp to skip syncing.")
        sys.exit(2)

    if (a.speed != 1.0) and not needs_video_for_output:
        print("ERROR: --speed requires --video.")
        sys.exit(2)

    if needs_video_for_output and not a.output_video:
        ip=Path(a.inp_video);suf=""
        if a.duration: suf+=f"_{a.duration}s"
        if a.speed!=1.0: suf+=f"_{a.speed}x"
        a.output_video=str(ip.stem)+suf+"_FINAL.mkv"
    
    print("="*80)
    print("  Japanese-Spanish Dual Subtitles - Pure Time-Based Alignment")
    print("="*80)
    print("\n[1/7] Loading...")
    jp_path = a.jp_srt
    temp_jp_path = None
    if sync_jp:
        ffsubsync_exe = a.ffsubsync_path
        if shutil.which(ffsubsync_exe) is None and not os.path.exists(ffsubsync_exe):
            print(f"ERROR: ffsubsync not found: {ffsubsync_exe}")
            sys.exit(2)
        if a.ffsubsync_out:
            jp_out = a.ffsubsync_out
        else:
            fd, jp_out = tempfile.mkstemp(prefix="jp_ffsubsync_", suffix=".srt")
            os.close(fd)
            temp_jp_path = jp_out
        cmd = [ffsubsync_exe, a.inp_video, "-i", a.jp_srt, "-o", jp_out, "--reference-stream", a.ffsubsync_ref]
        print(f"  Syncing JP subtitles with ffsubsync...")
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if result.returncode != 0:
            print("ERROR: ffsubsync failed")
            if result.stdout.strip():
                print(result.stdout.strip())
            if result.stderr.strip():
                print(result.stderr.strip())
            sys.exit(2)
        jp_path = jp_out
        print(f"  ✓ Synced JP subtitles: {jp_path}")

    jp_subs=parse_srt_file(jp_path)
    if temp_jp_path:
        try:
            os.remove(temp_jp_path)
        except Exception:
            pass
    es_subs=parse_srt_file(a.es_srt)
    
    # Align: Japanese timing drives, Spanish adapts
    pairs=match_subtitles(jp_subs, es_subs)
    
    # Filter by duration if specified
    needed=calc_subs_for_duration(pairs,a.duration)
    
    if a.duration:
        print(f"\n  ℹ Filtering to first {a.duration}s ({needed} pairs)")
        print(f"  ℹ At {a.speed}x speed = {a.duration/a.speed:.1f}s output")
    
    cnt=create_ass(pairs,a.out_ass,needed,a.cache,a.fontsize,a.primary_margin,a.secondary_margin,a.font,a.speed,a.romaji,romaji_conv)
    vid_ok=True
    if needs_video_for_output:
        vid_ok=create_video(a.inp_video,a.out_ass,a.output_video,a.duration,a.speed)
    
    print("\n"+"="*80)
    if vid_ok:
        print("  ✓ SUCCESS!")
        if needs_video_for_output:
            print(f"\nOUTPUT: {a.output_video}")
            print(f"        Japanese (top) + Spanish (bottom) subtitles")
            print(f"        Time-based overlap alignment")
        else:
            print(f"\nOUTPUT: {a.out_ass}")
    else:
        print("  FAILED")
    print("="*80+"\n")
if __name__=="__main__":
    if len(sys.argv)==1: sys.argv.append('-h')
    main()
