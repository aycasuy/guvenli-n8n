"""zap_tara.py ve saldiri_senaryolari.py yardımcılarının testleri (ağ, Docker, ZAP gerektirmez)."""
from datetime import date, datetime, timedelta

import pytest

import randevu_kurallari as rk
import saldiri_senaryolari as ss
import zap_tara as zt


# --- zap_tara ---

@pytest.mark.parametrize("bugun", [date(2026, 12, 7) + timedelta(days=i) for i in range(7)])
def test_ornek_govde_gecerli_bir_randevu(bugun):
    # ZAP her saldırıyı örnek istekten türetir: örnek geçersizse tarama sadece doğrulama hatasını
    # dener, veritabanına kadar inen yolları hiç zorlamaz.
    simdi = datetime(bugun.year, bugun.month, bugun.day, 12, 0, tzinfo=rk.ISTANBUL)
    rk.dogrula(zt.ornek_govde(bugun), simdi)  # hata atmamalı


def test_ornek_zaman_pazara_denk_gelmez():
    for i in range(14):
        z = rk.zamani_coz(zt.ornek_zaman(date(2026, 12, 1) + timedelta(days=i)))
        assert z.weekday() != 6


def test_openapi_sadece_randevu_yolu_ve_hedef_sunucu():
    for hedef, h in zt.HEDEFLER.items():
        spec = zt.openapi(hedef, date(2026, 12, 7))
        assert list(spec["paths"]) == [h["yol"]]          # /sohbet (LLM) asla taranmaz
        assert spec["servers"] == [{"url": h["sunucu"]}]
        sema = spec["paths"][h["yol"]]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert set(sema["properties"]) == set(rk.ALANLAR)
        assert set(sema["required"]) == set(rk.ZORUNLU)


def test_anahtar_once_ortamdan(tmp_path):
    env = tmp_path / ".env"
    env.write_text("RANDEVU_WEBHOOK_TOKEN=dosyadan\n", encoding="utf-8")
    assert zt.anahtar_oku({"RANDEVU_WEBHOOK_TOKEN": "ortamdan"}, env) == "ortamdan"


@pytest.mark.parametrize("satir, beklenen", [
    ("RANDEVU_WEBHOOK_TOKEN=abc123", "abc123"),
    ("RANDEVU_WEBHOOK_TOKEN = 'abc 123'", "abc 123"),
    ('RANDEVU_WEBHOOK_TOKEN="abc=123"', "abc=123"),
    ("RANDEVU_WEBHOOK_TOKEN=", None),
    ("# RANDEVU_WEBHOOK_TOKEN=yorum", None),
    ("RANDEVU_WEBHOOK_TOKEN_ESKI=baska", None),
])
def test_anahtar_env_dosyasindan_sadece_kendi_satiri(tmp_path, satir, beklenen):
    env = tmp_path / ".env"
    env.write_text(f"POSTGRES_PASSWORD=gizli\n{satir}\nN8N_ENCRYPTION_KEY=gizli2\n", encoding="utf-8")
    assert zt.anahtar_oku({}, env) == beklenen


def test_anahtar_dosya_yoksa_none(tmp_path):
    assert zt.anahtar_oku({}, tmp_path / "yok.env") is None


def test_zap_ortami_hedefe_gore():
    o = zt.zap_ortami("n8n", "k")
    assert o == {"ZAP_AUTH_HEADER": "X-Api-Key", "ZAP_AUTH_HEADER_VALUE": "k", "ZAP_AUTH_HEADER_SITE": "n8n"}
    # Form hedefinde anahtar hiç kullanılmaz: vekil kendisi ekler; ZAP sadece izinli Origin'i taşır.
    o = zt.zap_ortami("form", "k")
    assert o["ZAP_AUTH_HEADER"] == "Origin" and "k" not in o.values() and o["ZAP_AUTH_HEADER_SITE"] == "form"
    with pytest.raises(SystemExit):
        zt.zap_ortami("n8n", None)


def test_zap_komutu_anahtari_komut_satirina_yazmaz():
    komut = zt.zap_komutu("spec.json", "rapor")
    for ad in ("ZAP_AUTH_HEADER", "ZAP_AUTH_HEADER_VALUE", "ZAP_AUTH_HEADER_SITE"):
        i = komut.index(ad)
        assert komut[i - 1] == "-e"            # "-e AD": değer ortamdan, argv'de değil
    assert not any("=" in k for k in komut if k.startswith("ZAP_"))
    assert "--network" in komut and zt.AG in komut
    assert zt.ZAP_IMAJ.split("@")[1].startswith("sha256:")  # imaj özetle sabit


def test_ozetle_basliklari_almaz_ve_riske_gore_siralar():
    rapor = {"site": [{"alerts": [
        {"pluginid": "10049", "alert": "Non-Storable", "riskdesc": "Informational (Medium)", "count": "2",
         "instances": [{"method": "POST", "uri": "http://form:8080/api/randevu", "param": "",
                        "request-header": "X-Api-Key: GIZLI", "evidence": "x"}]},
        {"pluginid": "40018", "alert": "SQL Injection", "riskdesc": "High (Low)", "count": "1",
         "instances": [{"method": "POST", "uri": "http://n8n:5678/webhook/randevu", "param": "telefon"}]},
    ]}]}
    u = zt.ozetle(rapor)
    assert [x["kural"] for x in u] == ["40018", "10049"]
    assert u[0] == {"kural": "40018", "ad": "SQL Injection", "risk": "High", "guven": "Low", "sayi": 1, "durumlar": [],
                    "ornek": ["POST http://n8n:5678/webhook/randevu telefon"]}
    assert "GIZLI" not in repr(u)


def test_ozetle_bos_rapor():
    assert zt.ozetle({}) == []
    assert "Uyarı yok" in zt.markdown("n8n", [], 0, 0)


def test_sizinti_temizle(tmp_path):
    temiz, kirli = tmp_path / "a.json", tmp_path / "b.html"
    temiz.write_text("temiz", encoding="utf-8")
    kirli.write_text("baslik: ANAHTAR123", encoding="utf-8")
    assert zt.sizinti_temizle([temiz, kirli, tmp_path / "yok"], "ANAHTAR123") == ["b.html"]
    assert temiz.exists() and not kirli.exists()
    assert zt.sizinti_temizle([temiz], None) == []


def test_markdown_tablo_kacisi():
    u = [{"kural": "1", "ad": "A", "risk": "Low", "guven": "High", "sayi": 1, "ornek": ["GET /a|b "]}]
    assert "/a\\|b" in zt.markdown("form", u, 1, 1)


# --- saldiri_senaryolari ---

def test_yayinlanan_portlar_satir_satir_ve_dizi():
    satirlar = ('{"Service":"n8n","Publishers":[{"URL":"127.0.0.1","TargetPort":5678,"PublishedPort":5678}]}\n'
                '{"Service":"postgres","Publishers":[{"URL":"","TargetPort":5432,"PublishedPort":0}]}\n'
                '{"Service":"form","Publishers":[{"URL":"127.0.0.1","TargetPort":8080,"PublishedPort":8081}]}')
    beklenen = [("n8n", "127.0.0.1", 5678), ("form", "127.0.0.1", 8081)]
    assert ss.yayinlanan_portlar(satirlar) == beklenen
    dizi = "[" + ",".join(satirlar.splitlines()) + "]"
    assert ss.yayinlanan_portlar(dizi) == beklenen
    assert ss.sadece_yerel(beklenen)


@pytest.mark.parametrize("portlar", [
    [("n8n", "0.0.0.0", 5678)],
    [("n8n", "127.0.0.1", 5678), ("form", "::", 8081)],
    [],                                  # hiç port yoksa (konteyner kapalı) "savunuldu" denmez
])
def test_sadece_yerel_disari_acik_portu_yakalar(portlar):
    assert not ss.sadece_yerel(portlar)


def test_yanit_hata_kodu():
    assert ss.Yanit(400, b'{"hata":"EKSIK_ALAN"}').hata_kodu() == "EKSIK_ALAN"
    assert ss.Yanit(403, b"Authorization data is wrong!").hata_kodu() == ""
    assert ss.Yanit(400, b"[1]").hata_kodu() == ""


def test_durum_kontrolu():
    assert ss._durum(ss.Yanit(400, b'{"hata":"BILINMEYEN_ALAN"}'), {400}, "BILINMEYEN_ALAN")[0]
    # Doğru durum ama yanlış sebep: savunuldu sayılmaz (ör. eksik alan yüzünden 400).
    assert not ss._durum(ss.Yanit(400, b'{"hata":"EKSIK_ALAN"}'), {400}, "BILINMEYEN_ALAN")[0]
    assert not ss._durum(ss.Yanit(201, b"{}"), {403})[0]


def test_senaryo_kimlikleri_benzersiz_ve_taban_govde_gecerli():
    liste = ss.senaryolar()
    assert len({s.kimlik for s in liste}) == len(liste)
    # Bozulan gövdeler bile geçerli bir randevuya dayanıyor: tek koruma, bozulmanın kendisi.
    simdi = datetime.now(rk.ISTANBUL)
    rk.dogrula(ss.gecerli_gibi(), simdi)


def test_calistir_hatayi_basarisiz_sayar():
    def patlar():
        raise ConnectionRefusedError
    s = ss.Senaryo("X1", "test", "d", "b", patlar)
    assert ss.calistir([s])[0]["sonuc"] == "BAŞARISIZ"
    assert ss.calistir([s])[0]["gozlem"] == "hata: ConnectionRefusedError"


def test_ozetle_durum_kodlari_kanittan():
    rapor = {"site": [{"alerts": [{"pluginid": "100000", "alert": "Client Error", "riskdesc": "Informational (High)",
                                   "instances": [{"method": "POST", "uri": "u", "evidence": "409"},
                                                 {"method": "POST", "uri": "u", "evidence": "400"},
                                                 {"method": "POST", "uri": "u", "evidence": "telefon=+905..."}]}]}]}
    u = zt.ozetle(rapor)
    assert u[0]["durumlar"] == ["400", "409"] and u[0]["sayi"] == 3
    assert "yanıt: 400, 409" in zt.markdown("n8n", u, 0, 0)


def test_gecerli_gibi_zap_ile_cakismaz():
    g, z = ss.gecerli_gibi(), zt.ornek_govde(date.today())
    assert g["telefon"] == ss.SALDIRI_TEL != z["telefon"]
    assert g["randevu_zamani"] != z["randevu_zamani"]


@pytest.mark.parametrize("icerik, beklenen", [
    ("\ufeffRANDEVU_WEBHOOK_TOKEN=bom", "bom"),                 # Windows BOM
    ("export RANDEVU_WEBHOOK_TOKEN=abc", "abc"),
    ("RANDEVU_WEBHOOK_TOKEN=abc # yorum", "abc"),
    ("RANDEVU_WEBHOOK_TOKEN='a # b'", "a # b"),                 # tırnak içindeki # yorum değil
])
def test_anahtar_env_ozel_durumlar(tmp_path, icerik, beklenen):
    env = tmp_path / ".env"
    env.write_text(icerik + "\n", encoding="utf-8")
    assert zt.anahtar_oku({}, env) == beklenen


def test_servis_adlari_ve_compose_hatasi(monkeypatch):
    cikti = ('{"Service":"n8n","State":"running","Publishers":[]}\n'
             '{"Service":"form","State":"exited","Publishers":[]}')
    assert ss.servis_adlari(cikti) == {"n8n"}

    class R:
        returncode, stdout = 1, ""
    monkeypatch.setattr(ss.subprocess, "run", lambda *a, **k: R())
    # Docker cevap vermezse A01 "yayınlanmamış" diye geçmemeli (inceleme bulgusu).
    sonuc = ss.calistir([s for s in ss.senaryolar() if s.kimlik in ("A01", "A03")])
    assert [r["sonuc"] for r in sonuc] == ["BAŞARISIZ", "BAŞARISIZ"]


def test_eksik_konteyner_basarisiz(monkeypatch):
    class R:
        returncode = 0
        stdout = '{"Service":"n8n","State":"running","Publishers":[]}'
    monkeypatch.setattr(ss.subprocess, "run", lambda *a, **k: R())
    a01 = [s for s in ss.senaryolar() if s.kimlik == "A01"]
    assert ss.calistir(a01)[0]["sonuc"] == "BAŞARISIZ"


def test_lan_servis_kapaliysa_kararsiz(monkeypatch):
    monkeypatch.setattr(ss, "tcp_acik_mi", lambda *a, **k: False)
    gecti, gozlem = ss._lan()
    assert not gecti and "kararsız" in gozlem


def test_lan_adresi_rapora_yazilmaz(monkeypatch):
    monkeypatch.setattr(ss, "lan_ip", lambda: "192.168.55.66")
    monkeypatch.setattr(ss, "tcp_acik_mi", lambda ip, p, sure=2.0: ip == "127.0.0.1")
    gecti, gozlem = ss._lan()
    assert gecti and "192.168" not in gozlem


def test_calistir_psql_hatasini_yakalar():
    def patlar():
        raise RuntimeError("psql: baglanti yok")
    assert ss.calistir([ss.Senaryo("X2", "t", "d", "b", patlar)])[0]["sonuc"] == "BAŞARISIZ"
