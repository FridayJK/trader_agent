import pytest

from app.data.providers import _parse_tencent_suggest_text
from app.watchlist import infer_peer_group, normalize_stock_code


def test_normalize_stock_code():
    assert normalize_stock_code("000651") == "000651"
    assert normalize_stock_code("sz000651") == "000651"
    assert normalize_stock_code("000651.SZ") == "000651"
    assert normalize_stock_code("SH600519") == "600519"
    for bad in ("", "abc", "1234", "830799", "510300"):
        with pytest.raises(ValueError):
            normalize_stock_code(bad)


def test_infer_peer_group():
    assert infer_peer_group("白色家电") == "家电"
    assert infer_peer_group("白酒Ⅱ") == "消费"
    assert infer_peer_group("银行Ⅱ") == "金融"
    assert infer_peer_group("半导体") == "科技制造"
    assert infer_peer_group("化学制药") == "医药"
    assert infer_peer_group("煤炭开采") == "资源公用"
    assert infer_peer_group("未知行业") == "其他"


def test_parse_tencent_suggest_filters_funds_and_hk():
    text = ('v_hint="sz~000651~\\u683c\\u529b\\u7535\\u5668~gldq~GP-A^'
            'jj~000651~\\u62db\\u5546\\u62db\\u91d1\\u5b9d\\u8d27\\u5e01B~zszjbhbb~KJ-HB^'
            'hk~03750~\\u5b81\\u5fb7\\u65f6\\u4ee3~ndsd~GP"')
    out = _parse_tencent_suggest_text(text)
    assert out == [{"code": "000651", "name": "格力电器", "market": "SZ",
                    "symbol": "sz000651", "exchange": "SZ"}]
    assert _parse_tencent_suggest_text('v_hint=""') == []
