"""mc/pending_view.py — the trimmed question/plan view behind /api/floor/pending."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from mc import pending_view as pv  # noqa: E402


def _ask(qid='q1', **extra):
    return {'questions': [{'question': 'Which db?', 'header': 'DB', 'multiSelect': False,
                           'options': [{'label': 'pg', 'description': 'postgres'},
                                       {'label': 'sqlite', 'description': 'file'}],
                           'secret_field': 'must not leak'}],
            'question_id': qid, **extra}


def test_askuserquestion_shape_is_trimmed():
    s = {'waiting_for_question': True, 'pending_questions': [_ask('q1', tool_use_id='x')]}
    v = pv.view(s)
    assert v == {'kind': 'question', 'question_id': 'q1', 'pending_count': 1, 'trimmed': False,
                 'questions': [{'header': 'DB', 'question': 'Which db?', 'multiSelect': False,
                                'options': [{'label': 'pg', 'description': 'postgres'},
                                            {'label': 'sqlite', 'description': 'file'}]}]}
    assert 'secret_field' not in str(v) and 'tool_use_id' not in str(v)


def test_mc_question_shape_single_dict_questions():
    s = {'waiting_for_question': True, 'pending_questions': [
        {'questions': {'question': 'Ship it?', 'options': ['yes', 'no']}, 'question_id': 'abc'}]}
    v = pv.view(s)
    assert v['questions'][0]['options'] == [{'label': 'yes', 'description': ''},
                                            {'label': 'no', 'description': ''}]


def test_newest_entry_wins_and_count_reported():
    s = {'waiting_for_question': True, 'pending_questions': [_ask('old'), _ask('new')]}
    v = pv.view(s)
    assert (v['question_id'], v['pending_count']) == ('new', 2)


def test_malformed_entries_are_dropped_never_raised():
    assert pv.view(None) is None
    assert pv.view({'waiting_for_question': True}) is None
    assert pv.view({'waiting_for_question': True, 'pending_questions': 'nope'}) is None
    assert pv.view({'waiting_for_question': True, 'pending_questions': [7, None]}) is None
    assert pv.view({'waiting_for_question': True,
                    'pending_questions': [{'questions': [], 'question_id': 'a'}]}) is None
    assert pv.view({'waiting_for_question': True,
                    'pending_questions': [{'questions': [{'question': 'q'}]}]}) is None
    s = {'waiting_for_question': True, 'pending_questions': [
        {'question_id': 'a', 'questions': [5, {'question': ''},
                                           {'question': 'ok', 'options': [3, {'label': ''}, {'label': 'x'}]}]}]}
    v = pv.view(s)
    assert [q['question'] for q in v['questions']] == ['ok']
    assert v['questions'][0]['options'] == [{'label': 'x', 'description': ''}]


def test_caps_are_enforced():
    big = {'question': 'q' * 5000, 'header': 'h' * 999,
           'options': [{'label': 'l' * 999, 'description': 'd' * 999} for _ in range(30)]}
    s = {'waiting_for_question': True,
         'pending_questions': [{'question_id': 'a', 'questions': [dict(big) for _ in range(20)]}]}
    v = pv.view(s)
    assert len(v['questions']) == pv.MAX_QUESTIONS
    q = v['questions'][0]
    assert len(q['question']) == pv.MAX_QUESTION_CHARS and len(q['header']) == pv.MAX_HEADER_CHARS
    assert len(q['options']) == pv.MAX_OPTIONS
    assert len(q['options'][0]['label']) == pv.MAX_LABEL_CHARS
    assert len(q['options'][0]['description']) == pv.MAX_DESC_CHARS
    assert v['trimmed'] is True


def test_plan_entry_and_plan_wins_over_question():
    assert pv.view({'waiting_for_plan_approval': True}) == {'kind': 'plan', 'has_plan_file': False, 'plan_id': ''}
    both = {'waiting_for_plan_approval': True, 'waiting_for_question': True,
            'pending_questions': [_ask()]}
    assert pv.view(both)['kind'] == 'plan'


def test_not_waiting_is_none():
    assert pv.view({'pending_questions': [_ask()]}) is None


def test_plan_id_follows_the_plan_text(tmp_path):
    f = tmp_path / 'plan.md'
    f.write_text('1. a\n2. b', encoding='utf-8')
    s = {'waiting_for_plan_approval': True, 'plan_file': str(f)}
    first = pv.view(s)
    assert first['has_plan_file'] is True and first['plan_id'] == pv.plan_id_of_text('1. a\n2. b')
    f.write_text('1. a\n2. b\n3. c', encoding='utf-8')
    assert pv.view(s)['plan_id'] != first['plan_id']
    f.unlink()
    assert pv.view(s) == {'kind': 'plan', 'has_plan_file': False, 'plan_id': ''}
