import asyncio
from pathlib import Path

import pytest
from mcp.client import Client

from blisolver.config import Settings
from blisolver.mcp.server import build_server
from blisolver.songcut import lyric_review as review_module
from blisolver.songcut.lyric_review import (
    LyricCue,
    SongcutLyricReview,
    _check_mandarin_cues,
    _segments,
)
from blisolver.songcut.state import atomic_json, sha256


def bundle_for(tmp_path):
    root = tmp_path / 'out'
    root.mkdir()
    audio = root / 'audio.m4a'
    audio.write_bytes(b'immutable review audio')
    raw = root / 'lyrics.lrc'
    raw.write_text('[00:00.00]unexpected boilerplate\n')
    atomic_json(root / 'audio.json', {'decoded_duration': 48})
    atomic_json(root / 'provenance.json', {'clip': {'title': 'Test song', 'language': 'zh'}})
    atomic_json(root / 'lyrics.json', {'lines': [
        {'start': 0, 'end': 2, 'text': 'unexpected boilerplate'},
        {'start': 29, 'end': 46, 'text': '其他唱段'},
    ]})
    bundle = root / 'bundle.json'
    atomic_json(bundle, {'status': 'complete', 'audio': str(audio), 'audio_sha256': sha256(audio),
                         'artifacts': {str(file): sha256(file) for file in root.iterdir()}})
    return bundle, Settings(cache_dir=tmp_path / 'cache', out_dir=root)


def test_inspect_reports_both_clock_gap_and_unexpected_script(tmp_path):
    bundle, settings = bundle_for(tmp_path)
    result = SongcutLyricReview(bundle, settings).inspect()
    assert result['gaps_to_check_s'] == [[2, 29]]
    assert result['unexpected_script_cues'] == [0]
    assert result['initial_cue_count'] == 2


def test_dtw_anchors_ignore_heuristic_offsets_and_invalid_tokens():
    rows = [{'text': '春天', 'tokens': [
        {'text': '[_BEG_]', 't_dtw': -1},
        {'text': '春', 't_dtw': 735, 'offsets': {'from': 0}},
        {'text': '天', 't_dtw': 803},
        {'text': '\ufffd', 't_dtw': 831},
        {'text': '越界', 't_dtw': 2700},
    ]}]
    assert _segments(rows, 40, 64) == [{'text': '春天', 'anchors': [[0, 47.35, '春'], [1, 48.03, '天']]}]


def test_mcp_roundtrip_saves_a_separate_draft_grounded_in_token_timing(tmp_path, monkeypatch):
    bundle, settings = bundle_for(tmp_path)
    old_lrc = bundle.parent / 'lyrics.lrc'
    old_digest = sha256(old_lrc)
    model = tmp_path / 'ggml-small.bin'
    model.write_bytes(b'offline model')
    binary = tmp_path / 'whisper-cli'
    binary.write_bytes(b'offline binary')
    monkeypatch.setattr(review_module, 'whisper_model_path', lambda: str(model))
    monkeypatch.setattr(review_module, 'require_whisper_runtime', lambda path: str(binary))
    calls = []

    def transcribe(audio, config, exe, weights, language, start, end):
        calls.append((start, end))
        assert audio.name == 'audio.m4a'
        assert language == 'zh'
        return [{'text': '唱词', 'anchors': [[0, start + 7, '唱']]}]

    monkeypatch.setattr(review_module, '_transcribe_window', transcribe)
    job_id = 'a' * 32
    jobs = settings.cache_dir / 'songcut-jobs'
    result = jobs / f'{job_id}.result.json'
    atomic_json(result, {'status': 'complete', 'output': str(bundle.parent), 'clips': [
        {'id': 'clip', 'status': 'complete', 'bundle_json': str(bundle)},
    ]})
    atomic_json(jobs / f'{job_id}.json', {'result_path': str(result)})

    async def exercise():
        async with Client(build_server(settings)) as client:
            async def call(action, **kwargs):
                return await client.call_tool('review_songcut_lyrics', {
                    'job_id': job_id, 'clip_id': 'clip', 'action': action, **kwargs,
                })
            inspection = await call('inspect')
            assert inspection.structured_content['gaps_to_check_s'] == [[2, 29]]
            one = (await call('window', start_s=0, end_s=28)).structured_content['window_id']
            repeat = (await call('window', start_s=0, end_s=28)).structured_content['window_id']
            two = (await call('window', start_s=24, end_s=48)).structured_content['window_id']
            assert one == repeat and calls == [(0, 28), (24, 48)]
            fail = await call('draft', window_ids=[one], cues=[{'anchor': two + ':0', 'text': '唱词'}])
            assert fail.is_error
            cues = [
                {'anchor': one + ':0', 'text': '唱词'},
                {'anchor': two + ':0', 'text': '唱词', 'kind': 'uncertain'},
            ]
            draft = await call('draft', cues=cues)
            assert not draft.is_error
            assert draft.structured_content['uncovered_ranges_s'] == []
            assert draft.structured_content['uncertain_lines'] == 1
            assert draft.structured_content['uncertain_cues_s'] == [31]
            assert draft.structured_content['reviewed'] is False
            lrc_path = Path(draft.structured_content['lyrics_lrc'])
            assert lrc_path.read_text() == '[00:07.00]唱词\n[00:31.00]唱词［待核］\n'
            cues[1]['text'] += '［待核］'
            same_draft = await call('draft', cues=cues)
            assert same_draft.structured_content == draft.structured_content
            assert sha256(old_lrc) == old_digest

    asyncio.run(exercise())


def test_receipt_rejects_tampered_audio(tmp_path):
    bundle, settings = bundle_for(tmp_path)
    (bundle.parent / 'audio.m4a').write_bytes(b'substituted audio')
    with pytest.raises(ValueError, match='does not match'):
        SongcutLyricReview(bundle, settings)


def test_mandarin_draft_requires_nearby_phonetic_evidence():
    window = {'segments': [{'anchors': [[i, 8 + i / 4, char]
                                        for i, char in enumerate('小河牵牵流')]}]}
    confirmed = {'start': 8, 'text': '小河浅浅流', 'kind': 'lyric'}
    _check_mandarin_cues([confirmed], [window], 12)
    unsupported = {**confirmed, 'text': '晚风吹过远山'}
    with pytest.raises(ValueError, match='cue 1 at 8.000s'):
        _check_mandarin_cues([unsupported], [window], 12)
    _check_mandarin_cues([{**confirmed, 'text': '小河［待核］', 'kind': 'uncertain'}], [window], 12)


def test_save_requires_increasing_anchored_timing(tmp_path):
    bundle, settings = bundle_for(tmp_path)
    review = SongcutLyricReview(bundle, settings)
    key = 'a' * 24
    atomic_json(review.store / 'windows' / (key + '.json'), {
        'window_id': key, 'audio_sha256': review.audio_sha, 'range_s': [0, 12],
        'segments': [{'text': '唱词', 'anchors': [[0, 7, '唱']]}],
    })
    with pytest.raises(ValueError, match='strictly increasing'):
        review.write_draft([LyricCue(anchor=key + ':0', text='唱词')] * 2, [key])


def test_draft_can_use_many_windows_accumulated_across_rechecks(tmp_path):
    bundle, settings = bundle_for(tmp_path)
    review = SongcutLyricReview(bundle, settings)
    for i in range(61):
        key = f'{i:024x}'
        atomic_json(review.store / 'windows' / (key + '.json'), {
            'window_id': key, 'audio_sha256': review.audio_sha, 'range_s': [0, 12],
            'segments': [{'text': '唱词', 'anchors': [[0, 7, '唱']]}],
        })
    result = review.write_draft([LyricCue(anchor=key + ':0', text='唱词')])
    assert result['lyric_lines'] == 1
