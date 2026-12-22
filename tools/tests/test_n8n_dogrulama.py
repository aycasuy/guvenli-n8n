"""n8n Code node'undaki JavaScript doğrulaması, Python kurallarıyla aynı sonucu veriyor mu?

Aynı kurallar iki dilde yazıldı: n8n/akis1_dogrulama.js (n8n'de çalışan) ve
tools/randevu_kurallari.py (testlerin "doğru cevabı"). Bu test binlerce girdiyi iki tarafa
da verir; hata kodu ya da temizlenmiş veri farklıysa başarısız olur ("differential testing").
Node.js gerekir; yoksa test atlanır.
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import fake_data
import randevu_kurallari as kural
from conftest import ANLAR

KOK = Path(__file__).resolve().parents[2]
JS_KOD = KOK / "n8n" / "akis1_dogrulama.js"
KOSUCU = Path(__file__).with_name("n8n_kosucu.js")
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js yok")

# Kırpma, karakter ve biçim kurallarının sınırlarındaki karakterler.
ILGINC = (
    list(" \t\n\r\x0b\x0c\x1c\x1f\x85\xa0\u1680\u2000\u200a\u2028\u2029\u202f\u205f\u3000")
    + list("\u200b\u200c\u200d\u2060\ufeff")
    + list("\x00\x01\x7f\x9f\u202a\u202e\u2066\u2069\u200e")
    + ["\ud800", "\udfff", "😺", "İ", "ı", "ş", "ğ", "Ü", "@", ".", "+", "0", "5", "٣", "５", "a", "Z"]
)


def _ms(simdi: datetime) -> int:
    return int(simdi.timestamp() * 1000)


def _beklenen(veri: object, simdi: datetime) -> dict:
    """Python kurallarına göre Code node'unun ne döndürmesi gerektiği."""
    ham = json.dumps(veri, ensure_ascii=True).encode()
    try:
        if not kural.govde_boyutu_uygun(ham):
            raise kural.Hata("GECERSIZ_GOVDE")
        kural.dogrula(veri, simdi)
    except kural.Hata as h:
        return {"gecerli": False, "hata": h.kod}
    return {"gecerli": True, "veri": kural.temizle(veri)}


def _js_ile(vakalar: list[tuple[object, datetime]]) -> list[dict]:
    girdi = [
        {
            "json": {
                "body": veri,
                "headers": {"content-length": str(len(json.dumps(veri, ensure_ascii=True).encode()))},
            },
            "simdi_ms": _ms(simdi),
        }
        for veri, simdi in vakalar
    ]
    sonuc = subprocess.run(
        [NODE, str(KOSUCU), str(JS_KOD)],
        input=json.dumps(girdi, ensure_ascii=True).encode(),
        capture_output=True, check=True, timeout=120,
    )
    return json.loads(sonuc.stdout.decode("utf-8"))


def _karsilastir(vakalar: list[tuple[object, datetime]]) -> None:
    js = _js_ile(vakalar)
    farklar = []
    for (veri, simdi), j in zip(vakalar, js, strict=True):
        b = _beklenen(veri, simdi)
        j_ozet = {"gecerli": j.get("gecerli"), "hata": j.get("hata")} if not j.get("gecerli") else j
        if j_ozet != b:
            farklar.append((veri, simdi.isoformat(), b, j))
        elif not j["gecerli"]:
            # Mesaj alan adını söyleyebilir ama gönderilen değeri asla yansıtmamalı.
            assert j["durum"] == 400 and j["mesaj"]
    assert not farklar, f"{len(farklar)} fark; ilk 3: {farklar[:3]!r}"


def _simdiler(rng: random.Random, n: int) -> list[datetime]:
    """Gerçek saat milisaniyeli olduğu için 'şimdi' de milisaniyeli seçilir."""
    return [rng.choice(ANLAR) + timedelta(milliseconds=rng.randrange(0, 60_000)) for _ in range(n)]


def test_fake_data_vakalari_ayni_sonuc():
    vakalar = []
    for simdi in ANLAR:
        for vaka in fake_data.vakalari_uret(adet=50, hatali=40, tohum=7, simdi=simdi):
            vakalar.append((vaka.veri, simdi))
    _karsilastir(vakalar)


def _rastgele_metin(rng: random.Random, taban: str) -> str:
    s = list(taban)
    for _ in range(rng.randint(1, 4)):
        konum = rng.choice(["bas", "son", "orta"])
        k = rng.choice(ILGINC) * rng.choice([1, 1, 2])
        if konum == "bas":
            s.insert(0, k)
        elif konum == "son":
            s.append(k)
        else:
            s.insert(rng.randrange(len(s) + 1), k)
    return "".join(s)


def _rastgele_zaman(rng: random.Random, simdi: datetime) -> str:
    gun = simdi + timedelta(days=rng.choice([-1, 0, 1, 2, 6, 59, 60, 61]))
    yil, ay, g = gun.year, gun.month, gun.day
    if rng.random() < 0.15:
        ay, g = rng.choice([(2, 29), (2, 30), (13, 1), (0, 5), (4, 31), (12, 32)])
    saat = rng.choice([0, 8, 9, 10, 17, 18, 23, 24, rng.randrange(24)])
    dk = rng.choice([0, 30, 15, 29, 59, 60])
    sn = rng.choice([0, 0, 0, 1, 59, 60])
    s = f"{yil:04d}-{ay:02d}-{g:02d}T{saat:02d}:{dk:02d}:{sn:02d}"
    if rng.random() < 0.3:
        s += "." + rng.choice(["0", "000000", "5", "000001", "1234567", "500"])
    s += rng.choice(["+03:00", "Z", "+00:00", "-00:00", "+05:30", "-05:00", "+05:75",
                     "+23:59", "+24:00", "+23:99", "+0300", "", " +03:00", "+03"])
    if rng.random() < 0.1:
        s = rng.choice([" ", "\u200b", "\n"]) + s if rng.random() < 0.5 else s + "\ufeff"
    return s


def _rastgele_vaka(rng: random.Random, simdi: datetime) -> object:
    zaman = simdi + timedelta(days=1)
    veri = fake_data.gecerli_veri(rng, zaman.replace(hour=10, minute=0, second=0, microsecond=0))
    if veri["randevu_zamani"] and zaman.isoweekday() == 7:
        veri["randevu_zamani"] = (zaman + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0).isoformat()
    for _ in range(rng.randint(0, 3)):
        islem = rng.random()
        alan = rng.choice(kural.ALANLAR)
        if islem < 0.45 and isinstance(veri.get(alan), str):
            veri[alan] = _rastgele_metin(rng, veri[alan])
        elif islem < 0.6:
            veri["randevu_zamani"] = _rastgele_zaman(rng, simdi)
        elif islem < 0.7:
            veri[alan] = rng.choice([None, "", " ", 0, 1, True, False, [], {}, ["x"], 1.5, "true"])
        elif islem < 0.75:
            veri.pop(alan, None)
        elif islem < 0.8:
            veri[rng.choice(["__proto__", "constructor", "1", "durum", "Telefon", ""])] = "x"
        elif islem < 0.85:
            veri[alan] = rng.choice(ILGINC) * rng.choice([1, 2, 40, 41, 60, 61, 200, 201, 254, 255])
        elif islem < 0.9:
            veri["eposta"] = _rastgele_metin(rng, rng.choice(["a@b.c", "ayse@ornek.test", "a@b", "@b.c"]))
        elif islem < 0.92:
            veri["hayvan_turu"] = rng.choice(["Kedi", "KEDI", "kedi ", "köpek", "kus", "diğer", "tavsan"])
        elif islem < 0.95:
            veri["sebep"] = "ş" * rng.choice([1300, 1400, 2100])  # 4 KB sınırı (kaçışlı JSON'da)
    if rng.random() < 0.02:
        veri = rng.choice([[veri], "metin", 5, None, True])
    return veri


def test_rastgele_girdilerde_ayni_sonuc():
    rng = random.Random(20261207)
    simdiler = _simdiler(rng, 6000)
    vakalar = [(_rastgele_vaka(rng, s), s) for s in simdiler]
    # Testin işe yaradığından emin ol: hem geçerli hem çeşitli hatalı vakalar üretilmiş olmalı.
    kodlar = {_beklenen(v, s).get("hata") for v, s in vakalar}
    assert None in kodlar and len(kodlar) >= 15, kodlar
    _karsilastir(vakalar)


@pytest.mark.parametrize("zaman", [
    "2026-12-09T10:00:00+05:75",   # Python bunu +06:15 sayar
    "2026-12-09T10:00:00+23:59",
    "2026-12-09T10:00:00+24:00",
    "2026-12-09T24:00:00+03:00",
    "2026-12-09T10:00:60+03:00",
    "2026-12-09T17:30:00.000001+03:00",
    "2026-12-09T17:30:00.000000+03:00",
    "2026-12-09T07:00:00Z",
    "2026-12-09T06:00:00Z",
    "2028-02-29T10:00:00+03:00",
    "2100-02-29T10:00:00+03:00",   # 100'e bölünen yıl artık değil
    "2000-02-29T10:00:00+03:00",   # 400'e bölünen yıl artık
    "0000-01-01T10:00:00+03:00",
    "0001-01-01T00:00:00+05:00",
    "9999-12-31T23:59:59-23:59",
])
def test_zaman_sinirlari(zaman):
    taban = fake_data.gecerli_veri(random.Random(1), datetime(2026, 12, 9, 10, tzinfo=kural.ISTANBUL))
    taban["randevu_zamani"] = zaman
    _karsilastir([(taban, s) for s in ANLAR])


def test_bilinmeyen_alan_adi_yanita_yansimaz():
    veri = fake_data.gecerli_veri(random.Random(1), datetime(2026, 12, 9, 10, tzinfo=kural.ISTANBUL))
    veri["<script>alert(1)</script>"] = 1
    [j] = _js_ile([(veri, ANLAR[0])])
    assert j["hata"] == "BILINMEYEN_ALAN" and "script" not in j["mesaj"]


def test_deger_hicbir_hata_mesajina_yansimaz():
    rng = random.Random(3)
    vakalar = [(_rastgele_vaka(rng, s), s) for s in _simdiler(rng, 2000)]
    for (veri, _), j in zip(vakalar, _js_ile(vakalar), strict=True):
        if isinstance(veri, dict) and not j["gecerli"]:
            for d in veri.values():
                if isinstance(d, str) and len(d) >= 12:
                    assert d not in j["mesaj"]


# ---- Sözleşmenin kendisi (iki taraf aynı hatayı yapsa bile yakalansın) ----

ZWSP = chr(0x200B)  # sıfır genişlikli boşluk


def _taban() -> dict:
    return fake_data.gecerli_veri(random.Random(1), datetime(2026, 12, 9, 10, tzinfo=kural.ISTANBUL))


@pytest.mark.parametrize("deger", [ZWSP, f"{ZWSP} {ZWSP} {ZWSP}", f" {ZWSP}\t{ZWSP} ", chr(0xFEFF) + " " + ZWSP])
def test_sadece_gorunmez_karakter_bos_sayilir(deger):
    for alan in ("sahip_adi", "hayvan_adi"):
        veri = _taban()
        veri[alan] = deger
        assert _beklenen(veri, ANLAR[0]) == {"gecerli": False, "hata": "EKSIK_ALAN"}
        _karsilastir([(veri, ANLAR[0])])
    if "	" in deger:
        return  # isteğe bağlı alanda sekme karakter kontrolüne takılır (GECERSIZ_KARAKTER), doğru
    veri = _taban()
    veri["sebep"] = deger
    assert _beklenen(veri, ANLAR[0])["veri"]["sebep"] is None
    _karsilastir([(veri, ANLAR[0])])


def _js_ham(json_govde: object, basliklar: dict) -> dict:
    """Code node'unu başlıkları elle vererek çalıştırır (gzip, chunked senaryoları)."""
    girdi = [{"json": {"body": json_govde, "headers": basliklar}, "simdi_ms": _ms(ANLAR[0])}]
    sonuc = subprocess.run([NODE, str(KOSUCU), str(JS_KOD)], input=json.dumps(girdi).encode(),
                           capture_output=True, check=True, timeout=60)
    return json.loads(sonuc.stdout)[0]


def test_content_length_kucuk_ama_govde_buyuk_reddedilir():
    # gzip: n8n gövdeyi açar, Content-Length ise sıkıştırılmış boyutu (ör. 154 bayt) gösterir.
    veri = _taban()
    veri["sebep"] = "x" + " " * 100_000 + "x"
    j = _js_ham(veri, {"content-length": "154", "content-encoding": "gzip"})
    assert j["hata"] == "GECERSIZ_GOVDE"


def test_content_length_yoksa_govde_olculur():
    veri = _taban()
    veri["sebep"] = "x" * 5000
    assert _js_ham(veri, {})["hata"] == "GECERSIZ_GOVDE"
    assert _js_ham(_taban(), {})["gecerli"] is True


def test_kirpma_dogrusal_zamanda():
    # Eski regex'li kırpma "x" + 100.000 boşluk + "x" girdisinde 16 sn sürüyordu (karesel).
    # 4 KB sınırı bu girdiyi kırpmadan önce durdurduğu için kirp() burada doğrudan çağrılır.
    kod = JS_KOD.read_text(encoding="utf-8")
    sadece_fonksiyonlar = kod[: kod.index("// ---- n8n'in çalıştırdığı kısım ----")]
    betik = sadece_fonksiyonlar + (
        "\nconst s = 'x' + ' '.repeat(200000) + 'x';"
        "\nconst t = Date.now(); kirp(s); kirp(' '.repeat(200000) + 'x');"
        "\nprocess.stdout.write(String(Date.now() - t));"
    )
    sonuc = subprocess.run([NODE, "-e", betik], capture_output=True, check=True, timeout=60)
    assert int(sonuc.stdout) < 500, f"kirp() {int(sonuc.stdout)} ms sürdü"


def test_asiri_ic_ice_govde_cokmez():
    derin = []
    for _ in range(10):
        derin = [derin]
    veri = {"sahip_adi": derin}
    j = _js_ham(veri, {})
    assert j.get("gecerli") is False and "beklenmeyen_hata" not in j


def test_eposta_alanindan_ikinci_alici_ve_baslik_eklenemez():
    """Akış 4 bu adresi Gmail'in "To" alanına koyar: satır sonu, virgül ya da "<>" geçmemeli."""
    simdi = ANLAR[0] if isinstance(ANLAR, (list, tuple)) else next(iter(ANLAR.values()))
    [v] = fake_data.vakalari_uret(1, 0, 5, simdi)[:1]
    kotu = ["a@ornek.test\r\nBcc: k@ornek.test", "a@ornek.test\nBcc: k@ornek.test", "a@ornek.test,k@ornek.test",
            "a@ornek.test;k@ornek.test", "k@ornek.test <a@ornek.test>", ["a@ornek.test", "k@ornek.test"]]
    sonuc = _js_ile([({**v.veri, "eposta": e}, simdi) for e in ["a@ornek.test", *kotu]])
    assert [s["gecerli"] for s in sonuc] == [True] + [False] * len(kotu), sonuc
