"""Inspect local lyric drafts and time separate revisions against the rendered audio."""

from __future__ import annotations

import json
import math
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config import Settings
from ..transcribe import require_whisper_runtime, whisper_model_path
from .audio import AudioEngine
from .lyrics import lrc
from .state import atomic_json, file_lock, identity, read_json, sha256

_REVIEW_VERSION = 1
_MAX_WINDOW_S = 31
_UNCERTAIN_MARK = '［待核］'
_DTW_MODELS = (
    'large-v3-turbo', 'large-v3', 'large-v2', 'large-v1',
    'medium.en', 'medium', 'small.en', 'small', 'base.en', 'base', 'tiny.en', 'tiny',
)


class LyricCue(BaseModel):
    model_config = ConfigDict(extra='forbid')

    anchor: str = Field(pattern=r'^[a-f0-9]{24}:[0-9]{1,4}$')
    text: str = Field(max_length=120)
    kind: Literal['lyric', 'uncertain', 'clear'] = 'lyric'

    @field_validator('text')
    @classmethod
    def single_clean_line(cls, value: str) -> str:
        if any(c in value for c in '\r\n[]') or any(ord(c) < 32 for c in value):
            raise ValueError('use one plain-text lyric line')
        return value.strip()


class SongcutLyricReview:
    def __init__(self, bundle_path: Path, settings: Settings):
        self.bundle_path = bundle_path.resolve()
        self.settings = settings
        self.bundle = read_json(self.bundle_path)
        if not self.bundle or self.bundle.get('status') != 'complete':
            raise ValueError('select a completed songcut clip')
        self.audio = self.artifact(Path(self.bundle['audio']).name)
        self.audio_sha = self.bundle['audio_sha256']
        if sha256(self.audio) != self.audio_sha:
            raise ValueError('songcut audio no longer matches its receipt')
        self.duration = float(read_json(self.artifact('audio.json'))['decoded_duration'])
        if not math.isfinite(self.duration) or self.duration <= 0:
            raise ValueError('invalid decoded audio duration')
        provenance = read_json(self.artifact('provenance.json'))
        self.clip = provenance['clip']
        self.language = self.clip.get('language') or 'auto'
        self.original = read_json(self.artifact('lyrics.json'))
        review_key = identity([_REVIEW_VERSION, sha256(self.bundle_path), self.audio_sha])
        self.store = settings.cache_dir.resolve() / 'songcut-lyrics' / review_key

    def artifact(self, name: str) -> Path:
        path = self.bundle_path.parent / name
        if (path.resolve() != path or not path.is_file()
                or self.bundle['artifacts'].get(str(path)) != sha256(path)):
            raise ValueError(f'{name} does not match the songcut receipt')
        return path

    def inspect(self, cursor: int = 0) -> dict:
        cues = self.original.get('lines', [])
        gaps = []
        previous = 0.0
        for cue in cues:
            if cue['start'] - previous >= 8:
                gaps.append([round(previous, 2), round(cue['start'], 2)])
            previous = max(previous, cue['end'])
        if self.duration - previous >= 8:
            gaps.append([round(previous, 2), round(self.duration, 2)])
        page = cues[cursor:cursor + 80]
        return {'status': 'needs_review', 'audio_sha256': self.audio_sha,
                'title': self.clip.get('title'), 'duration_s': self.duration, 'language': self.language,
                'initial_cues': [{k: c[k] for k in ('start', 'end', 'text')} for c in page],
                'next_cursor': cursor + len(page) if cursor + len(page) < len(cues) else None,
                'gaps_to_check_s': gaps[:80], 'initial_cue_count': len(cues),
                'unexpected_script_cues': [cursor + i for i, c in enumerate(page)
                                           if self.language.startswith('zh') and _only_latin(c['text'])],
                'note': 'Gaps can be music. Recheck the actual audio windows before editing.'}

    def window(self, start_s: float, end_s: float) -> dict:
        if not 0 <= start_s < end_s <= self.duration + .02 or end_s - start_s > _MAX_WINDOW_S:
            raise ValueError('choose an interval of at most 31 seconds inside the decoded audio')
        start_s, end_s = round(start_s, 3), round(min(end_s, self.duration), 3)
        if end_s <= start_s:
            raise ValueError('the interval is too short to decode')
        model = Path(whisper_model_path()).resolve()
        executable = Path(require_whisper_runtime(str(model))).resolve()
        model_identity = {'model': model.name, 'model_sha256': sha256(model),
                          'binary_sha256': sha256(executable)}
        key = identity([self.audio_sha, start_s, end_s, self.language, model_identity])[:24]
        path = self.store / 'windows' / (key + '.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(path.with_suffix('.lock')):
            if result := read_json(path):
                return result
            segments = _transcribe_window(self.audio, self.settings, executable, model,
                                          self.language, start_s, end_s)
            result = {'status': 'evidence', 'window_id': key, 'audio_sha256': self.audio_sha,
                      'range_s': [start_s, end_s], **model_identity, 'segments': segments}
            atomic_json(path, result)
        return result

    def write_draft(self, cues: list[LyricCue], window_ids: list[str] | None = None) -> dict:
        if window_ids is None:
            window_ids = [path.stem for path in (self.store / 'windows').glob('*.json')]
        keys = sorted(set(window_ids))
        windows = {key: self._load_window(key) for key in keys}
        anchors = {
            f'{key}:{token[0]}': token[1]
            for key, window in windows.items()
            for segment in window['segments'] for token in segment['anchors']
        }
        rows = []
        previous = -1.0
        for i, cue in enumerate(cues, 1):
            if cue.anchor not in anchors:
                raise ValueError('each cue must use an anchor from a listed window of this audio')
            start = anchors[cue.anchor]
            if not previous < start <= self.duration or round(previous * 100) >= round(start * 100):
                raise ValueError(f'cue {i} at {start:.3f}s must follow the previous cue at {previous:.3f}s '
                                 'with strictly increasing LRC times')
            if (cue.kind == 'clear') != (cue.text == ''):
                raise ValueError('only clear cues may have empty text')
            text = cue.text
            if cue.kind == 'uncertain' and not text.endswith(_UNCERTAIN_MARK):
                text += _UNCERTAIN_MARK
            rows.append({'start': start, 'anchor': cue.anchor, 'text': text, 'kind': cue.kind})
            previous = start
        if not any(c['kind'] != 'clear' for c in rows):
            raise ValueError('include at least one lyric or explicitly uncertain cue')
        if self.language.startswith('zh'):
            _check_mandarin_cues(rows, windows.values(), self.duration)
        merged = _merged_ranges(window['range_s'] for window in windows.values())
        uncovered = _gaps(merged, self.duration)
        body = {'audio_sha256': self.audio_sha, 'duration_s': self.duration,
                'review_status': 'draft', 'reviewed': False, 'cues': rows,
                'window_ids': list(windows), 'covered_ranges_s': merged,
                'uncovered_ranges_s': uncovered}
        draft = self.store / 'drafts' / identity(body)[:24]
        draft.mkdir(parents=True, exist_ok=True)
        lyric = draft / 'lyrics.lrc'
        with file_lock(draft / '.lock'):
            atomic_json(draft / 'review.json', body)
            pending = lyric.with_suffix('.tmp')
            pending.write_text(lrc(rows), encoding='utf-8')
            pending.replace(lyric)
        uncertain = [cue['start'] for cue in rows if cue['kind'] == 'uncertain']
        return {'status': 'draft', 'review_status': 'draft', 'reviewed': False,
                'lyrics_lrc': str(lyric), 'review_json': str(draft / 'review.json'),
                'audio_sha256': self.audio_sha, 'lyric_lines': sum(c['kind'] != 'clear' for c in rows),
                'uncertain_lines': len(uncertain), 'uncertain_cues_s': uncertain,
                'uncovered_ranges_s': uncovered}

    def _load_window(self, key: str) -> dict:
        if not re.fullmatch(r'[a-f0-9]{24}', key):
            raise ValueError('invalid window id')
        window = read_json(self.store / 'windows' / (key + '.json'))
        if not window or window['audio_sha256'] != self.audio_sha or window['window_id'] != key:
            raise ValueError('window belongs to a different audio file or has not been checked')
        return window


def _only_latin(text: str) -> bool:
    return len(re.findall(r'[A-Za-z]+', text)) >= 2 and not re.search(r'[\u3400-\u9fff]', text)


def _syllables(text: str) -> list[str]:
    from pypinyin import lazy_pinyin

    return lazy_pinyin(''.join(re.findall(r'[\u3400-\u9fff]', text)))


def _check_mandarin_cues(rows: list[dict], windows, duration: float) -> None:
    streams = [[(anchor[1], syllable) for segment in window['segments']
                for anchor in segment['anchors'] for syllable in _syllables(anchor[2])]
               for window in windows]
    ends = [*(row['start'] for row in rows[1:]), duration]
    for i, (row, end) in enumerate(zip(rows, ends, strict=True), 1):
        if row['kind'] == 'clear':
            continue
        plain = row['text'].removesuffix(_UNCERTAIN_MARK).strip()
        wanted = _syllables(plain)
        if len(wanted) >= 5 and not _matches_mandarin(wanted, streams, row['start'], end):
            raise ValueError(f'cue {i} at {row["start"]:.3f}s lacks enough aligned Mandarin evidence. '
                             'Recheck the interval or keep only supported words, mark uncertain, and use ［待核］.')


def _matches_mandarin(wanted: list[str], streams: list[list[tuple[float, str]]],
                      start: float, end: float) -> bool:
    # The threshold only catches weak support. It allows homophones and small omissions.
    minimum = len(wanted) - 1
    for stream in streams:
        local = [(time, syllable) for time, syllable in stream if start - .55 <= time <= end + .48]
        for i, (time, _) in enumerate(local):
            if time > start + .8:
                break
            for size in range(minimum, len(wanted) + 3):
                candidate = [syllable for _, syllable in local[i:i + size]]
                if SequenceMatcher(None, wanted, candidate, autojunk=False).ratio() >= .6:
                    return True
    return False


def _transcribe_window(audio: Path, settings: Settings, executable: Path, model: Path,
                       language: str, start_s: float, end_s: float) -> list[dict]:
    model_type = next((name for name in _DTW_MODELS if re.match(
        rf'ggml-{re.escape(name)}(?:-|\.bin$)', model.name)), None)
    if model_type is None:
        raise ValueError('lyrics review needs a named whisper.cpp GGML model for token timing')
    with TemporaryDirectory(prefix='songcut-lyrics-') as directory:
        wav = Path(directory) / 'window.wav'
        AudioEngine(settings.ffmpeg_path).pcm(audio, wav, start_s, end_s, rate=16000, channels=1, bits=16)
        prefix = wav.with_suffix('')
        cmd = [str(executable), '-m', str(model), '-f', str(wav), '-l', language,
               '-nfa', '-dtw', model_type.replace('large-v', 'large.v'), '-ojf', '-of', str(prefix)]
        try:
            subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            raw = json.loads(prefix.with_suffix('.json').read_text(encoding='utf-8', errors='replace'))
        except (subprocess.SubprocessError, OSError, ValueError) as exc:
            raise RuntimeError('local Whisper window failed; check the runtime or retry a shorter interval') from exc
    return _segments(raw['transcription'], start_s, end_s)


def _segments(rows: list[dict], start_s: float, end_s: float) -> list[dict]:
    output = []
    counter = 0
    for row in rows:
        anchors = []
        for token in row.get('tokens', []):
            offset = token.get('t_dtw', -1)
            text = token.get('text', '').strip()
            time = round(start_s + offset / 100, 3)
            if offset >= 0 and start_s <= time <= end_s and text and '\ufffd' not in text:
                anchors.append([counter, time, text])
                counter += 1
        if row['text'].strip():
            output.append({'text': row['text'].strip(), 'anchors': anchors})
    return output


def _merged_ranges(ranges) -> list[list[float]]:
    merged: list[list[float]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _gaps(ranges: list[list[float]], duration: float) -> list[list[float]]:
    return [[start, end] for start, end in
            zip([0.0, *(r[1] for r in ranges)], [*(r[0] for r in ranges), duration], strict=True)
            if end - start > .01]
