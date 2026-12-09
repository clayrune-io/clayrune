"""Campaign budget validation, comparisons and save guard."""

from math import isfinite


class ChangeRefused(ValueError):
    """A campaign budget change requires a person's save (HTTP 403)."""


def _amount(budget: dict) -> float:
    try:
        amount = float(budget.get('amount') or 0)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return amount if isfinite(amount) else 0.0


def amount_increased(previous: dict, proposed: dict) -> bool:
    return _amount(proposed) > _amount(previous)


def check_save_shape(how: object) -> None:
    if not how:
        return
    if not isinstance(how, dict):
        raise ValueError('How must be a JSON object.')
    budget = how.get('budget')
    if budget and not isinstance(budget, dict):
        raise ValueError('Campaign budget must be a JSON object.')


def check_nonperson_save(previous: dict, how: dict | None) -> None:
    if previous.get('source', 'none') == 'none':
        return
    proposed = (how or {}).get('budget') or {}
    if proposed.get('source', 'none') == 'none' or amount_increased(previous, proposed):
        raise ChangeRefused('Only a person can remove or raise a campaign budget. '
                            'If you are an agent editing other fields in How, send the existing budget back unchanged.')
