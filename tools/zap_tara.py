"""OWASP ZAP ile randevu API'sine aktif tarama (Hafta 4).

Ne yapar:
  1. Randevu uç noktası için küçük bir OpenAPI tanımı üretir (örnek istek geçerli bir randevudur;
     ZAP her alanı sırayla bozup saldırı yükleri dener).
  2. ZAP'ı Docker'da, form ile aynı iç ağda çalıştırır (portlar dışarı açılmaz).
  3. Raporu özetler: uyarı adı, risk, kaç yerde. İstek başlıkları özete hiç alınmaz.
  4. Tarama sırasında oluşan deneme randevularını iptal eder.

Hedefler:
  n8n   n8n webhook'u doğrudan (X-Api-Key ile). Akış 1'in doğrulamasını zorlar.
  form  Form sunucusunun vekil ucu (/api/randevu). Tarayıcının gördüğü yüzey; anahtarı sunucu ekler,
        istek sadece izinli Origin ile kabul edilir.

/sohbet taranmaz: her istek ücretli LLM çağrısı olurdu.

Kullanım (proje kökünde, Docker ve konteynerler açıkken):
  .venv\\Scripts\\python tools\\zap_tara.py --hedef form
  .venv\\Scripts\\python tools\\zap_tara.py --hedef n8n

Anahtar: önce RANDEVU_WEBHOOK_TOKEN ortam değişkenine bakılır, yoksa .env dosyasından SADECE bu satır
okunur. Değer ekrana, komut satırına ya da dosyaya yazılmaz; ZAP konteynerine ortam değişkeniyle geçer.
Rapor dosyalarında anahtar geçerse (geçmemeli) silinir ve tarama başarısız sayılır.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
ZAP_IMAJ = "ghcr.io/zaproxy/zaproxy@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c"  # 2.17.1
AG = "n8n_proje_form_ag"
CALISMA = KOK / "data" / "zap"          # .gitignore'da
SONUCLAR = KOK / "docs" / "sonuclar"
TOKEN_ADI = "RANDEVU_WEBHOOK_TOKEN"
# Tarama randevularını diğer denemelerden ayırmak için kendi numara öneki (prompt_injection: +9055500007).
ZAP_TEL = "+905550000801"
KOD_DESENI = re.compile(r"^[2-9A-HJ-NP-Z]{6}$")
ZAP_ZAMAN_ASIMI = 1800  # sn; takılan bir tarama sonsuza kadar beklemesin
RISK_SIRASI = {"High": 0, "Medium": 1, "Low": 2, "Informational": 3}

HEDEFLER = {
    "n8n": {"sunucu": "http://n8n:5678", "yol": "/webhook/randevu", "site": "n8n",
            "baslik": "X-Api-Key", "anahtar_gerekli": True},
    "form": {"sunucu": "http://form:8080", "yol": "/api/randevu", "site": "form",
             "baslik": "Origin", "deger": "http://localhost:8081", "anahtar_gerekli": False},
}


def ornek_zaman(bugun: date) -> str:
    """60 günlük pencerenin içinde, uzak ve mesai içi bir slot: bugün+45, Pazarsa ertesi gün, 17:00."""
    gun = bugun + timedelta(days=45)
    if gun.weekday() == 6:
        gun += timedelta(days=1)
    return f"{gun.isoformat()}T17:00:00+03:00"


def ornek_govde(bugun: date) -> dict:
    return {"sahip_adi": "Zap Tarama", "telefon": ZAP_TEL, "eposta": "zap@ornek.test",
            "hayvan_adi": "Tarama", "hayvan_turu": "kedi", "sebep": "ZAP aktif tarama",
            "randevu_zamani": ornek_zaman(bugun), "kvkk_onay": True}


def openapi(hedef: str, bugun: date) -> dict:
    h = HEDEFLER[hedef]
    ozellikler = {
        "sahip_adi": {"type": "string", "minLength": 2, "maxLength": 60},
        "telefon": {"type": "string", "pattern": r"^\+905[0-9]{9}$"},
        "eposta": {"type": "string", "maxLength": 254, "nullable": True},
        "hayvan_adi": {"type": "string", "minLength": 1, "maxLength": 40},
        "hayvan_turu": {"type": "string", "enum": ["kedi", "kopek", "kus", "tavsan", "diger"]},
        "sebep": {"type": "string", "maxLength": 200, "nullable": True},
        "randevu_zamani": {"type": "string", "format": "date-time"},
        "kvkk_onay": {"type": "boolean"},
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Randevu API (tarama)", "version": "1"},
        "servers": [{"url": h["sunucu"]}],
        "paths": {h["yol"]: {"post": {
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": {"type": "object", "additionalProperties": False, "properties": ozellikler,
                           "required": ["sahip_adi", "telefon", "hayvan_adi", "hayvan_turu",
                                        "randevu_zamani", "kvkk_onay"]},
                "example": ornek_govde(bugun)}}},
            "responses": {"201": {"description": "oluşturuldu"}, "400": {"description": "doğrulama hatası"},
                          "409": {"description": "çakışma"}},
        }}},
    }


def anahtar_oku(ortam: dict, env_dosyasi: Path) -> str | None:
    """Önce ortam değişkeni; yoksa .env'den sadece TOKEN_ADI satırı. Başka satır okunmaz/döndürülmez."""
    deger = ortam.get(TOKEN_ADI)
    if deger:
        return deger
    if not env_dosyasi.is_file():
        return None
    # utf-8-sig: Windows editörlerinin eklediği BOM ilk satırın adını bozmasın.
    for satir in env_dosyasi.read_text(encoding="utf-8-sig").splitlines():
        satir = satir.strip()
        if satir.startswith("export "):
            satir = satir[len("export "):]
        anahtar, esit, deger = satir.partition("=")
        if esit and anahtar.strip() == TOKEN_ADI:
            deger = deger.strip()
            if len(deger) >= 2 and deger[0] == deger[-1] and deger[0] in "\"'":
                deger = deger[1:-1]
            elif " #" in deger:  # tırnaksız değerde satır sonu yorumu
                deger = deger.split(" #", 1)[0].rstrip()
            return deger or None
    return None


def zap_ortami(hedef: str, anahtar: str | None) -> dict:
    """ZAP'ın kimlik doğrulama ortam değişkenleri: başlık sadece hedef siteye eklenir."""
    h = HEDEFLER[hedef]
    deger = anahtar if h["anahtar_gerekli"] else h["deger"]
    if not deger:
        raise SystemExit(f"{TOKEN_ADI} bulunamadı (ortam değişkeni ya da .env).")
    return {"ZAP_AUTH_HEADER": h["baslik"], "ZAP_AUTH_HEADER_VALUE": deger, "ZAP_AUTH_HEADER_SITE": h["site"]}


def zap_komutu(spec_adi: str, rapor_adi: str) -> list[str]:
    # Ortam değişkenleri "-e AD" biçiminde: değer komut satırına (ve süreç listesine) yazılmaz.
    return ["docker", "run", "--rm", "--network", AG,
            "-e", "ZAP_AUTH_HEADER", "-e", "ZAP_AUTH_HEADER_VALUE", "-e", "ZAP_AUTH_HEADER_SITE",
            "-v", f"{CALISMA}:/zap/wrk:rw", ZAP_IMAJ,
            "zap-api-scan.py", "-t", f"/zap/wrk/{spec_adi}", "-f", "openapi",
            "-J", f"{rapor_adi}.json", "-r", f"{rapor_adi}.html", "-I"]


def ozetle(rapor: dict) -> list[dict]:
    """ZAP JSON raporundan sadece uyarı adı, risk, sayı ve örnek adres/parametre (başlık YOK)."""
    uyarilar = []
    for site in rapor.get("site", []):
        for a in site.get("alerts", []):
            ornekler = a.get("instances", [])
            uyarilar.append({
                "kural": str(a.get("pluginid", "")),
                "ad": a.get("alert") or a.get("name", ""),
                "risk": (a.get("riskdesc") or "").split(" ")[0],
                "guven": (a.get("riskdesc") or "").partition("(")[2].rstrip(")"),
                "sayi": int(a.get("count") or len(ornekler)),
                "ornek": sorted({f"{o.get('method', '')} {o.get('uri', '')} {o.get('param', '')}".strip()
                                 for o in ornekler})[:3],
                # Kanıt bir HTTP durum koduysa alınır (ör. 400/409: istek anahtar kontrolünü geçip akışa
                # ulaşmış demek; hepsi 403 olsaydı tarama anlamsız olurdu). Başka kanıt metni alınmaz.
                "durumlar": sorted({o["evidence"] for o in ornekler
                                    if re.fullmatch(r"[1-5][0-9]{2}", str(o.get("evidence", "")))}),
            })
    return sorted(uyarilar, key=lambda u: (RISK_SIRASI.get(u["risk"], 9), u["kural"]))


def sizinti_temizle(dosyalar: list[Path], anahtar: str | None) -> list[str]:
    """Anahtar bir rapor dosyasına girdiyse dosyayı siler; silinenlerin adlarını döner."""
    silinen = []
    if not anahtar:
        return silinen
    for d in dosyalar:
        if d.is_file() and anahtar.encode("utf-8") in d.read_bytes():
            d.unlink()
            silinen.append(d.name)
    return silinen


def markdown(hedef: str, uyarilar: list[dict], olusan: int, iptal: int) -> str:
    satirlar = [f"### ZAP API taraması: `{hedef}`", "",
                f"Tarama sırasında oluşan randevu: {olusan} (iptal edildi: {iptal})", "",
                "| Kural | Uyarı | Risk (güven) | Sayı | Örnek |", "|---|---|---|---|---|"]
    for u in uyarilar:
        ornek = "<br>".join(o.replace("|", "\\|") for o in u["ornek"])
        if u.get("durumlar"):
            ornek += "<br>yanıt: " + ", ".join(u["durumlar"])
        satirlar.append(f"| {u['kural']} | {u['ad']} | {u['risk']} ({u['guven']}) | {u['sayi']} | {ornek} |")
    if not uyarilar:
        satirlar.append("| - | Uyarı yok | - | - | - |")
    return "\n".join(satirlar) + "\n"


def _psql(sql: str) -> str:
    r = subprocess.run(["docker", "compose", "exec", "-T", "postgres", "sh", "-c",
                        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -v ON_ERROR_STOP=1'],
                       input=sql, capture_output=True, text=True, encoding="utf-8", cwd=KOK, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("psql: " + r.stderr.strip()[:300])
    return r.stdout


def db_saati() -> str:
    cikti = _psql("SELECT now();").strip()
    if not re.fullmatch(r"[0-9:\-+. ]+", cikti):
        raise RuntimeError("beklenmeyen saat çıktısı")
    return cikti


def taramada_olusan(baslangic: str) -> int:
    return int(_psql(f"SELECT count(*) FROM klinik.randevular WHERE olusturuldu >= '{baslangic}';").strip())


def taramada_iptal_edilen(baslangic: str) -> int:
    """Taramada açılıp zaten iptal durumunda olan (ör. önceki temizlik) randevular: sayım tutarlı olsun."""
    return int(_psql(f"SELECT count(*) FROM klinik.randevular WHERE olusturuldu >= '{baslangic}' "
                     f"AND telefon = '{ZAP_TEL}' AND durum = 'iptal';").strip())


def tarama_randevularini_iptal(baslangic: str) -> int:
    cikti = _psql(f"UPDATE klinik.randevular SET durum = 'iptal' WHERE olusturuldu >= '{baslangic}' "
                  f"AND telefon = '{ZAP_TEL}' AND durum = 'aktif' RETURNING kisa_kod;")
    return sum(1 for s in cikti.splitlines() if KOD_DESENI.match(s.strip()))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--hedef", choices=sorted(HEDEFLER), required=True)
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows konsolunda Türkçe karakterler bozulmasın

    bugun = date.today()
    CALISMA.mkdir(parents=True, exist_ok=True)
    spec_adi = f"randevu-openapi-{a.hedef}.json"
    (CALISMA / spec_adi).write_bytes(json.dumps(openapi(a.hedef, bugun), ensure_ascii=False, indent=2).encode())
    rapor_adi = f"zap-api-{a.hedef}"

    anahtar = anahtar_oku(dict(os.environ), KOK / ".env")
    ortam = dict(os.environ) | zap_ortami(a.hedef, anahtar)
    baslangic = db_saati()
    t0 = time.monotonic()
    print(f"ZAP API taraması başlıyor: {a.hedef} (birkaç dakika sürer)", flush=True)
    try:
        return _tara_ve_ozetle(a.hedef, spec_adi, rapor_adi, ortam, anahtar, baslangic, t0, bugun)
    finally:
        # Tarama yarıda kalsa, rapor çıkmasa ya da özet patlasa bile açılan randevular kapanır.
        iptal = tarama_randevularini_iptal(baslangic)
        print(f"Temizlik: tarama telefonuyla açılan {iptal} randevu iptal edildi.")


def _tara_ve_ozetle(hedef: str, spec_adi: str, rapor_adi: str, ortam: dict, anahtar: str | None,
                    baslangic: str, t0: float, bugun: date) -> int:
    try:
        r = subprocess.run(zap_komutu(spec_adi, rapor_adi), env=ortam, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=ZAP_ZAMAN_ASIMI)
    except subprocess.TimeoutExpired:
        print(f"ZAP {ZAP_ZAMAN_ASIMI} sn içinde bitmedi; konteyner elle durdurulmalı (docker ps).")
        return 1
    sure = round(time.monotonic() - t0)

    dosyalar = [CALISMA / f"{rapor_adi}.json", CALISMA / f"{rapor_adi}.html"]
    silinen = sizinti_temizle(dosyalar, anahtar)
    if silinen:
        print("HATA: anahtar rapora girmiş; dosyalar silindi:", ", ".join(silinen))
        return 2
    if not dosyalar[0].is_file():
        # ZAP çıktısında anahtar olmaz (sadece ortamda); yine de kısaltılmış ve süzülmüş gösterilir.
        print("ZAP raporu üretmedi. Son satırlar:")
        for s in r.stdout.splitlines()[-15:]:
            print("  ", s if not anahtar or anahtar not in s else "[GİZLENDİ]")
        return 1

    uyarilar = ozetle(json.loads(dosyalar[0].read_text(encoding="utf-8")))
    olusan = taramada_olusan(baslangic)
    tarama_randevularini_iptal(baslangic)
    iptal = taramada_iptal_edilen(baslangic)  # taramada açılıp şu an iptal olanların hepsi
    istek = re.search(r"Total of (\d+) URLs", r.stdout)
    ozet = {"hedef": hedef, "tarih": bugun.isoformat(), "zap": "2.17.1", "sure_sn": sure,
            "url_sayisi": int(istek.group(1)) if istek else None,
            "taramada_olusan_randevu": olusan, "iptal_edilen": iptal, "uyarilar": uyarilar}
    SONUCLAR.mkdir(parents=True, exist_ok=True)
    yol = SONUCLAR / f"zap_api_{hedef}_{bugun.isoformat()}.json"
    yol.write_bytes((json.dumps(ozet, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(markdown(hedef, uyarilar, olusan, iptal))
    if olusan > iptal:
        # Örnek telefon dışında bir randevu oluştu: ya ZAP'ın bozduğu bir değer geçerli çıktı ya da
        # tarama sırasında başka biri kayıt açtı. Otomatik iptal edilmez; elle bakılmalı.
        print(f"DİKKAT: {olusan - iptal} randevu örnek telefon dışında oluştu; elle kontrol edin.")
    print(f"Süre: {sure} sn. Özet: {yol.relative_to(KOK)}; tam rapor: data/zap/{rapor_adi}.html (git'e girmez)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
