"""N6: sizes of a drawing that are not finite numbers end with a code."""
from __future__ import annotations

import pytest  # parameters

from relief_anything.contracts import ReliefError  # refusals of the engine
from relief_anything.engine.svg import sanitise_svg  # under test

# Root attributes whose numbers, or what is computed from them, are not finite.
NOT_FINITE = {
    "nan_size": 'viewBox="0 0 nan nan"',
    "inf_size": 'viewBox="0 0 inf 10"',
    "too_large_to_hold": 'viewBox="0 0 1e999 1e999"',
    "nan_origin": 'viewBox="nan 0 10 10"',
    "inf_origin": 'viewBox="0 -inf 10 10"',
    "ratio_overflows": 'viewBox="0 0 1e308 1e-308" height="100"',
    "scale_overflows": 'viewBox="0 0 5e-324 5e-324"',
    "nan_with_a_size": 'viewBox="0 0 nan 10" width="10" height="10"',
}


def drawing(attributes: str) -> bytes:
    """A square with these root attributes. Args: attributes. Returns: file."""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}>'
        '<rect width="5" height="5"/></svg>'
    ).encode()


@pytest.mark.parametrize("attributes", NOT_FINITE.values(), ids=NOT_FINITE.keys())
def test_sizes_that_are_not_finite_make_the_drawing_unreadable(attributes):
    """They used to leave as ValueError or OverflowError from round()."""
    with pytest.raises(ReliefError) as refusal:
        sanitise_svg(drawing(attributes))
    assert refusal.value.code == "image_unreadable"


@pytest.mark.parametrize("size", ["nan", "inf", "1e999"])
def test_an_unusable_width_is_ignored_like_any_unreadable_one(size):
    """The viewBox then gives the size, as it did before."""
    text = sanitise_svg(drawing(f'width="{size}" height="{size}" viewBox="0 0 10 20"'))
    assert 'width="1500"' in text and 'height="3000"' in text
