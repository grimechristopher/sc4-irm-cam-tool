import pytest

from plugin_scanner.rules import (
    irm_violation,
    biased_bc,
    compute_derived_stats,
    STAGE_VS_DENSITY,
    natural_stage,
    cam_target_stage,
    is_growable_industrial_zone,
)


def test_irm_violation_i_d_must_be_medium_only():
    assert irm_violation("I-D", {8}) is False
    assert irm_violation("I-D", {9}) is True
    assert irm_violation("I-D", {7}) is True
    assert irm_violation("I-D", {7, 8}) is True


def test_irm_violation_i_ht_must_be_high_only():
    assert irm_violation("I-HT", {9}) is False
    assert irm_violation("I-HT", {8}) is True


def test_irm_violation_i_m_is_never_flagged():
    assert irm_violation("I-M", {8}) is False
    assert irm_violation("I-M", {9}) is False
    assert irm_violation("I-M", {7}) is False


def test_stage_vs_density_i_ht_stage3_matches_astra_zeneca():
    # 4x4 lot = 16 tiles, I-HT stage 3 -> ratio 19.1 -> ~305.6, real building
    # is 292 (author's own number, close but not required to be identical).
    ratio = STAGE_VS_DENSITY["I-HT"][3 - 1]
    assert ratio == pytest.approx(19.1)
    assert round(16 * ratio) == 306


def test_biased_bc_matches_astra_zeneca():
    assert biased_bc(292) == 292  # sqrt(292/500) < 1, so min(500,292)*1


def test_compute_derived_stats_matches_astra_zeneca_exactly():
    stats = compute_derived_stats(
        purpose="I-HT",
        capacity=292,
        width=61.2313,
        height=18.7903,
        depth=63.129,
    )
    assert stats["pollution_air"] == 7
    assert stats["pollution_water"] == 2
    assert stats["pollution_garbage"] == 4
    assert stats["power_consumed"] == 53
    assert stats["water_consumed"] == 49
    assert stats["building_value"] == 2295
    assert stats["worth"] == 274
    assert stats["bulldoze_cost"] == 274
    assert stats["construction_time"] == 27
    assert stats["max_fire_stage"] == 4


def test_natural_stage_finds_closest_density_match():
    # Astra Zeneca: 16 tiles, I-HT, capacity 292. Ratios: stage3=19.1->306,
    # stage2=12.2->195, stage4=28.9->462. 306 is closest to 292.
    assert natural_stage("I-HT", tiles=16, capacity=292) == 3


def test_natural_stage_handles_capacity_below_stage_one():
    # Below the lowest ratio's implied capacity -> clamp to stage 1.
    assert natural_stage("I-HT", tiles=16, capacity=1) == 1


def test_natural_stage_handles_capacity_above_stage_nine():
    # Above the highest ratio's implied capacity -> clamp to stage 9.
    assert natural_stage("I-HT", tiles=16, capacity=100000) == 9


def test_cam_target_stage_adds_one_capped_at_nine():
    assert cam_target_stage(3) == 4
    assert cam_target_stage(8) == 9  # 8+1=9, exactly at cap
    assert cam_target_stage(9) == 9


def test_cam_target_capacity_for_astra_zeneca():
    # Full pipeline: natural stage 3 -> target stage 4 -> new capacity.
    stage = cam_target_stage(natural_stage("I-HT", tiles=16, capacity=292))
    assert stage == 4
    ratio = STAGE_VS_DENSITY["I-HT"][stage - 1]
    assert round(16 * ratio) == 462


def test_is_growable_industrial_zone_accepts_low_medium_high():
    assert is_growable_industrial_zone({7}) is True
    assert is_growable_industrial_zone({8}) is True
    assert is_growable_industrial_zone({9}) is True
    assert is_growable_industrial_zone({8, 9}) is True  # unusual mix, but every value is still industrial


def test_is_growable_industrial_zone_rejects_plopped_and_other_specials():
    assert is_growable_industrial_zone({15}) is False  # Plopped building
    assert is_growable_industrial_zone({10}) is False  # Military
    assert is_growable_industrial_zone({0}) is False   # None
    assert is_growable_industrial_zone(set()) is False # empty
    assert is_growable_industrial_zone(None) is False  # missing entirely


def test_is_growable_industrial_zone_rejects_mixed_with_non_industrial():
    # A zone_types set mixing a real industrial value with a non-industrial one
    # most plausibly indicates malformed or unusual exemplar data (a single
    # exemplar's own ZoneTypes property listing multiple values including a
    # non-industrial one) -- NOT multi-lot-bundle folder accumulation, since
    # scanner.py's accumulator overwrites zone_types per entry rather than
    # merging them, so it can never produce a mix from two separate lots.
    # Err toward not-evaluating rather than evaluating on suspect data.
    assert is_growable_industrial_zone({8, 15}) is False
