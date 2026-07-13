from plugin_scanner import constants as C


def test_property_ids_and_lookups():
    assert C.PROP_PURPOSE == 0x27812833
    assert C.PROP_CAPACITY_SATISFIED == 0x27812834
    assert C.PROP_GROWTH_STAGE == 0x27812837
    assert C.PROP_ZONE_TYPES == 0x88EDC793
    assert C.PURPOSE_VALUE_TO_NAME[8] == "I-HT"
    assert C.DEMAND_ID["I-HT"] == 0x00004400
    assert C.ZONE_HIGH == 9 and C.ZONE_MEDIUM == 8 and C.ZONE_LOW == 7
