from datetime import datetime, timedelta

import pytest

import randevu_kurallari as kural

# 2026-12-07 Pazartesi. Haftanın her günü + gece yarısına yakın saatler:
# "yarın Pazar mı", "dün hafta sonu mu" gibi tarih sınırı hatalarını yakalamak için.
_PAZARTESI = datetime(2026, 12, 7, tzinfo=kural.ISTANBUL)
ANLAR = [
    _PAZARTESI + timedelta(days=gun, hours=saat, minutes=dakika)
    for gun in range(7)
    for saat, dakika in ((0, 5), (10, 0), (17, 45), (23, 55))
]


@pytest.fixture(params=ANLAR, ids=lambda d: d.strftime("%a-%H%M"))
def simdi(request):
    return request.param
