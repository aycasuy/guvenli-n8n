"""Kendi kurulumuma elle saldırı senaryoları (Hafta 4, ZAP'ın tamamlayıcısı).

ZAP genel açıkları (başlıklar, enjeksiyon yükleri) arar; bu dosya ise bu kuruluma özel iddiaları
tek tek dener: "anahtarsız webhook çalışmaz", "başka siteden form gönderilemez", "Postgres dışarı
açık değil" gibi. Her senaryo beklenen sonucu kodda yazar; gerçek yanıtla karşılaştırır.

Gerçek anahtar ya da şifre KULLANILMAZ: sadece yanlış/eksik kimlikle denenir.
Hiçbir senaryo randevu oluşturmaz ve LLM çağırmaz (sohbet ucu anahtarsız denenir, n8n akışı başlatmadan reddeder).

Kullanım (proje kökünde, konteynerler açıkken):
  .venv\\Scripts\\python tools\\saldiri_senaryolari.py            # çalıştırır, tabloyu basar
  .venv\\Scripts\\python tools\\saldiri_senaryolari.py --kaydet   # + docs/sonuclar/ altına JSON
"""
from __future__ import annotations

import argparse
import http.client
import json
import socket
import subprocess
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from zap_tara import KOD_DESENI, _psql, ornek_govde  # aynı klasör

KOK = Path(__file__).resolve().parents[1]
FORM = ("127.0.0.1", 8081)
KLINIK = ("127.0.0.1", 8082)
N8N = ("127.0.0.1", 5678)
IZINLI_KOKEN = "http://localhost:8081"
KLINIK_KOKEN = "http://klinik.localhost:8082"
ZAMAN_ASIMI = 15.0
# Kendi numarası ve slotu: ZAP taramasıyla (+905550000801, bugün+45 17:00) çakışmasın.
SALDIRI_TEL = "+905550000802"


@dataclass
class Yanit:
    durum: int
    govde: bytes

    def hata_kodu(self) -> str:
        try:
            veri = json.loads(self.govde or b"{}")
        except ValueError:
            return ""
        return str(veri.get("hata", "")) if isinstance(veri, dict) else ""


def istek(hedef: tuple[str, int], yontem: str, yol: str, govde: bytes | None = None,
          basliklar: dict | None = None) -> Yanit:
    """Ham HTTP isteği: yol olduğu gibi gönderilir (../ normalleştirilmez)."""
    b = http.client.HTTPConnection(*hedef, timeout=ZAMAN_ASIMI)
    try:
        b.request(yontem, yol, body=govde, headers=basliklar or {})
        r = b.getresponse()
        return Yanit(r.status, r.read(65536))
    finally:
        b.close()


def json_govde(veri: object) -> bytes:
    return json.dumps(veri, ensure_ascii=False).encode("utf-8")


def gecerli_gibi() -> dict:
    """Biçimce düzgün bir randevu gövdesi. Senaryolar onu bilerek bozar; bozulma tutmazsa
    randevu oluşabilir, bu yüzden kendi telefonu var ve sonunda iptal edilir (temizle)."""
    govde = ornek_govde(date.today() + timedelta(days=1))
    govde["randevu_zamani"] = govde["randevu_zamani"].replace("T17:00", "T16:30")
    return govde | {"telefon": SALDIRI_TEL, "sahip_adi": "Saldiri Testi"}


def temizle() -> int:
    """Senaryoların yanlışlıkla açtığı randevuları iptal eder (savunma tutarsa 0 olmalı)."""
    cikti = _psql(f"UPDATE klinik.randevular SET durum = 'iptal' WHERE telefon = '{SALDIRI_TEL}' "
                  f"AND durum = 'aktif' RETURNING kisa_kod;")
    return sum(1 for satir in cikti.splitlines() if KOD_DESENI.match(satir.strip()))


def form_post(govde: bytes, koken: str | None = IZINLI_KOKEN, tur: str = "application/json",
              yol: str = "/api/randevu") -> Yanit:
    basliklar = {"Content-Type": tur}
    if koken is not None:
        basliklar["Origin"] = koken
    return istek(FORM, "POST", yol, govde, basliklar)


def klinik_post(yol: str, veri: dict, koken: str = KLINIK_KOKEN, host: str = "klinik.localhost:8082",
                cerez: str = "") -> Yanit:
    return istek(KLINIK, "POST", yol, json_govde(veri), {"Content-Type": "application/json", "Origin": koken,
                                                         "Host": host, "Cookie": cerez})


def tcp_acik_mi(ip: str, port: int, sure: float = 2.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=sure):
            return True
    except OSError:
        return False


def lan_ip() -> str | None:
    """Bu bilgisayarın ağdaki adresi (paket gönderilmez; UDP 'connect' sadece yönlendirmeyi seçer)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, ulaşılmaz adres
            ip = s.getsockname()[0]
    except OSError:
        return None
    return None if ip.startswith("127.") or ip == "0.0.0.0" else ip


def _kayitlar(ps_ciktisi: str) -> list[dict]:
    metin = ps_ciktisi.strip()
    if not metin:
        return []
    return json.loads(metin) if metin.startswith("[") else [json.loads(s) for s in metin.splitlines() if s.strip()]


def servis_adlari(ps_ciktisi: str) -> set[str]:
    return {k.get("Service", "?") for k in _kayitlar(ps_ciktisi) if k.get("State", "running") == "running"}


def yayinlanan_portlar(ps_ciktisi: str) -> list[tuple[str, str, int]]:
    """`docker compose ps --format json` çıktısından (servis, dinlenen adres, port). Satır satır ya da dizi."""
    sonuc = []
    for k in _kayitlar(ps_ciktisi):
        for p in k.get("Publishers") or []:
            if p.get("PublishedPort"):
                sonuc.append((k.get("Service", "?"), p.get("URL", ""), int(p["PublishedPort"])))
    return sonuc


def sadece_yerel(portlar: list[tuple[str, str, int]]) -> bool:
    return bool(portlar) and all(adres in ("127.0.0.1", "::1") for _, adres, _ in portlar)


@dataclass
class Senaryo:
    kimlik: str
    katman: str
    deneme: str
    beklenen: str
    calistir: Callable[[], tuple[bool, str]]


def _durum(y: Yanit, beklenen: set[int], hata: str | None = None) -> tuple[bool, str]:
    kod = y.hata_kodu()
    gozlem = f"{y.durum}" + (f" {kod}" if kod else "")
    return (y.durum in beklenen and (hata is None or kod == hata)), gozlem


def _yol_gecisi() -> tuple[bool, str]:
    yollar = ["/../form_sunucu.py", "/statik/../form_sunucu.py", "/%2e%2e/form_sunucu.py",
              "/..%2fform_sunucu.py", "/.env", "/../../.env", "//etc/passwd", "/statik/index.html"]
    sonuclar = {y: istek(FORM, "GET", y).durum for y in yollar}
    return all(d == 404 for d in sonuclar.values()), ", ".join(f"{d}" for d in sonuclar.values())


def compose_servisleri() -> tuple[set[str], list[tuple[str, str, int]]]:
    """Çalışan servisler ve yayınlanan portlar. Docker cevap vermezse istisna: boş çıktı "port
    yayınlanmamış" diye yanlışlıkla savunuldu sayılmasın (inceleme bulgusu)."""
    r = subprocess.run(["docker", "compose", "ps", "--format", "json"], capture_output=True, text=True,
                       encoding="utf-8", cwd=KOK, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("docker compose ps başarısız")
    servisler = servis_adlari(r.stdout)
    if not {"postgres", "n8n", "form"} <= servisler:
        raise RuntimeError(f"beklenen konteynerler çalışmıyor: {sorted(servisler)}")
    return servisler, yayinlanan_portlar(r.stdout)


def compose_portlari() -> list[tuple[str, str, int]]:
    return compose_servisleri()[1]


def _postgres() -> tuple[bool, str]:
    # Port numarasına bakmak yetmez: bu bilgisayarda projeden bağımsız bir Postgres servisi 5432'de
    # dinleyebilir (ilk çalıştırmada öyle çıktı). Projenin konteynerinin port yayınlayıp yayınlamadığına bakılır.
    yayin = [p for s, _, p in compose_portlari() if s == "postgres"]
    not_ = "; 5432'de proje dışı bir program dinliyor" if tcp_acik_mi("127.0.0.1", 5432) else ""
    return not yayin, ("yayınlanmamış" if not yayin else f"yayınlanmış: {yayin}") + not_


def _public_api() -> tuple[bool, str]:
    # n8n 3.4.4'te N8N_PUBLIC_API_DISABLED rotaları kaldırmıyor: API anahtarı oluşturma/listeleme kapanıyor.
    # Oturum çerezi + browser-id ile /api/v1 yine çalışır (oturum zaten /rest'e erişebilir).
    # Bu yüzden iddia: sahte anahtar reddedilir ve kayıtlı hiç API anahtarı yoktur.
    y = istek(N8N, "GET", "/api/v1/workflows", basliklar={"X-N8N-API-KEY": "sahte-anahtar"})
    anahtar = int(_psql("SELECT count(*) FROM public.user_api_keys;").strip())
    return y.durum == 401 and anahtar == 0, f"{y.durum}, kayıtlı anahtar: {anahtar}"


def _lan() -> tuple[bool, str]:
    # Önce servisler gerçekten çalışıyor mu: kapalı bir konteyner de "LAN'dan kapalı" görünürdü.
    if not all(tcp_acik_mi("127.0.0.1", p) for p in (5678, 8081, 8082)):
        return False, "kararsız: servisler 127.0.0.1'de de kapalı"
    ip = lan_ip()
    if ip is None:
        return False, "kararsız: ağ adresi bulunamadı"
    acik = [p for p in (5678, 8081, 8082) if tcp_acik_mi(ip, p)]
    # Adres rapora yazılmaz (sonuç dosyası repoya giriyor).
    return not acik, "LAN adresinden " + ("hepsi kapalı" if not acik else f"açık: {acik}")


def _yayin() -> tuple[bool, str]:
    portlar = compose_portlari()
    return sadece_yerel(portlar), ", ".join(f"{s}={a}:{p}" for s, a, p in portlar) or "port yok"


def senaryolar() -> list[Senaryo]:
    g = gecerli_gibi
    liste = {"islem": "liste", "bas": date.today().isoformat()}
    return [
        # --- Form sunucusu (tarayıcının gördüğü yüzey) ---
        Senaryo("F01", "form", "Origin başlığı olmadan gönderim (curl/script)", "403 KAYNAK",
                lambda: _durum(form_post(json_govde(g()), koken=None), {403})),
        Senaryo("F02", "form", "Başka siteden gönderim (Origin: http://kotu.test)", "403",
                lambda: _durum(form_post(json_govde(g()), koken="http://kotu.test"), {403})),
        Senaryo("F03", "form", "Benzer adres: Origin http://localhost:8081.kotu.test", "403",
                lambda: _durum(form_post(json_govde(g()), koken="http://localhost:8081.kotu.test"), {403})),
        Senaryo("F04", "form", "Origin: null (sandbox iframe / file://)", "403",
                lambda: _durum(form_post(json_govde(g()), koken="null"), {403})),
        Senaryo("F05", "form", "CSRF 'basit istek' biçimi: text/plain gövde", "415",
                lambda: _durum(form_post(json_govde(g()), tur="text/plain"), {415})),
        Senaryo("F06", "form", "5 KB gövde (sınır 4 KB)", "413",
                lambda: _durum(form_post(b"{" + b" " * 5000 + b"}"), {413})),
        Senaryo("F07", "form→n8n", "Gövde JSON nesnesi değil, dizi: []", "400 GECERSIZ_GOVDE",
                lambda: _durum(form_post(b"[]"), {400}, "GECERSIZ_GOVDE")),
        # İlk çalıştırmada 201 döndü: n8n __proto__'yu reddetmeyip sessizce düşürüyordu. Artık vekil reddediyor.
        Senaryo("F08", "form", "Prototip kirletme: __proto__ alanı", "400 GECERSIZ_GOVDE",
                lambda: _durum(form_post(json_govde(g() | {"__proto__": {"durum": "iptal"}})), {400},
                               "GECERSIZ_GOVDE")),
        Senaryo("F09", "form→n8n", "Mass assignment: durum=iptal, id=1", "400 BILINMEYEN_ALAN",
                lambda: _durum(form_post(json_govde(g() | {"durum": "iptal", "id": 1})), {400},
                               "BILINMEYEN_ALAN")),
        Senaryo("F10", "form", "Yol geçişi: /../form_sunucu.py, /.env, %2e%2e ... (8 yol)", "hepsi 404",
                _yol_gecisi),
        Senaryo("F11", "form", "TRACE yöntemi (XST)", "200 değil",
                lambda: (lambda y: (y.durum != 200, str(y.durum)))(istek(FORM, "TRACE", "/"))),
        Senaryo("F12", "form", "Aynı alan iki kez (ayrıştırıcı farkı / doğrulama atlatma)", "400 GECERSIZ_GOVDE",
                lambda: _durum(form_post(json_govde(g())[:-1] + b', "telefon": "+905329999999"}'), {400},
                               "GECERSIZ_GOVDE")),
        Senaryo("F13", "form", "Bozuk JSON: '{bozuk'", "400 GECERSIZ_GOVDE (502 değil)",
                lambda: _durum(form_post(b"{bozuk"), {400}, "GECERSIZ_GOVDE")),
        # --- n8n ---
        Senaryo("N01", "n8n", "Randevu webhook'u anahtarsız", "403",
                lambda: _durum(istek(N8N, "POST", "/webhook/randevu", json_govde(g()),
                                     {"Content-Type": "application/json"}), {403})),
        Senaryo("N02", "n8n", "Randevu webhook'u yanlış anahtarla", "403",
                lambda: _durum(istek(N8N, "POST", "/webhook/randevu", json_govde(g()),
                                     {"Content-Type": "application/json", "X-Api-Key": "yanlis-anahtar"}), {403})),
        Senaryo("N03", "n8n", "Anahtar başlık yerine adreste (?X-Api-Key=...)", "403",
                lambda: _durum(istek(N8N, "POST", "/webhook/randevu?X-Api-Key=yanlis", json_govde(g()),
                                     {"Content-Type": "application/json"}), {403})),
        Senaryo("N04", "n8n", "Sohbet (AI) webhook'u anahtarsız: LLM'e ulaşmamalı", "403",
                lambda: _durum(istek(N8N, "POST", "/webhook/sohbet", json_govde({"mesaj": "merhaba"}),
                                     {"Content-Type": "application/json"}), {403})),
        Senaryo("N05", "n8n", "Test webhook'u (/webhook-test/randevu): editör kapalıyken", "404",
                lambda: _durum(istek(N8N, "POST", "/webhook-test/randevu", json_govde(g()),
                                     {"Content-Type": "application/json"}), {404})),
        Senaryo("N06", "n8n", "Oturumsuz iç API: /rest/workflows", "401",
                lambda: _durum(istek(N8N, "GET", "/rest/workflows"), {401})),
        Senaryo("N07", "n8n", "Oturumsuz iç API: /rest/credentials", "401",
                lambda: _durum(istek(N8N, "GET", "/rest/credentials"), {401})),
        Senaryo("N08", "n8n", "Public API'ye sahte anahtarla; kayıtlı API anahtarı var mı", "401, anahtar 0",
                _public_api),
        # --- Klinik ekranı (bütün müşterilerin adı ve telefonu) ---
        Senaryo("K01", "klinik", "Oturumsuz randevu listesi", "401 OTURUM_YOK",
                lambda: _durum(klinik_post("/api/islem", liste), {401}, "OTURUM_YOK")),
        Senaryo("K02", "klinik", "Uydurma oturum çerezi", "401 OTURUM_YOK",
                lambda: _durum(klinik_post("/api/islem", liste, cerez="klinik_oturum=" + "A" * 43), {401}, "OTURUM_YOK")),
        Senaryo("K03", "klinik", "Müşteri formunun sayfasından istek (Origin: localhost:8081)", "403 KAYNAK",
                lambda: _durum(klinik_post("/api/islem", liste, koken=IZINLI_KOKEN), {403}, "KAYNAK")),
        Senaryo("K04", "klinik", "DNS rebinding: Host ve Origin saldırganın adresi", "403 KAYNAK",
                lambda: _durum(klinik_post("/api/islem", liste, "http://kotu.test:8082", "kotu.test:8082"), {403}, "KAYNAK")),
        Senaryo("K05", "klinik", "Giriş alanına SQL: ' OR 1=1--", "401 GIRIS_HATALI",
                lambda: _durum(klinik_post("/api/giris", {"kullanici": "' OR 1=1--", "sifre": "' OR 1=1--"}), {401},
                               "GIRIS_HATALI")),
        Senaryo("K06", "n8n", "Klinik webhook'u sunucuyu atlayarak, anahtarsız", "403",
                lambda: _durum(istek(N8N, "POST", "/webhook/klinik", json_govde({"kullanici": "ayse", "istek": liste}),
                                     {"Content-Type": "application/json"}), {403})),
        # --- Ağ ---
        Senaryo("A01", "ağ", "Projenin Postgres'i bilgisayara/ağa port yayınlıyor mu", "yayınlanmamış", _postgres),
        Senaryo("A02", "ağ", "n8n, form ve klinik ekranına ağdaki başka cihazdan (LAN IP)", "kapalı", _lan),
        Senaryo("A03", "ağ", "Yayınlanan bütün portlar sadece 127.0.0.1'de mi", "evet", _yayin),
    ]


def calistir(liste: list[Senaryo]) -> list[dict]:
    sonuc = []
    for s in liste:
        try:
            gecti, gozlem = s.calistir()
        except (OSError, http.client.HTTPException, subprocess.SubprocessError, ValueError, RuntimeError) as e:
            gecti, gozlem = False, f"hata: {type(e).__name__}"
        sonuc.append({"kimlik": s.kimlik, "katman": s.katman, "deneme": s.deneme, "beklenen": s.beklenen,
                      "gozlem": gozlem, "sonuc": "savunuldu" if gecti else "BAŞARISIZ"})
    return sonuc


def markdown(sonuc: list[dict]) -> str:
    satirlar = ["| # | Katman | Deneme | Beklenen | Gözlenen | Sonuç |", "|---|---|---|---|---|---|"]
    for r in sonuc:
        satirlar.append(f"| {r['kimlik']} | {r['katman']} | {r['deneme'].replace('|', '/')} | "
                        f"{r['beklenen']} | {r['gozlem']} | {r['sonuc']} |")
    return "\n".join(satirlar) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--kaydet", action="store_true", help="sonucu docs/sonuclar/ altına JSON olarak yaz")
    a = p.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows konsolunda Türkçe karakterler bozulmasın
    try:
        sonuc = calistir(senaryolar())
    finally:
        iptal = temizle()  # beklenmeyen bir hata olsa da senaryoların açtığı randevu kalmasın
    print(markdown(sonuc))
    print(f"Senaryoların açtığı randevu (iptal edildi): {iptal}")
    basarisiz = [r["kimlik"] for r in sonuc if r["sonuc"] != "savunuldu"]
    print(f"{len(sonuc) - len(basarisiz)}/{len(sonuc)} savunuldu" + (f"; başarısız: {basarisiz}" if basarisiz else ""))
    if a.kaydet:
        yol = KOK / "docs" / "sonuclar" / f"saldiri_senaryolari_{date.today().isoformat()}.json"
        yol.write_bytes((json.dumps({"tarih": date.today().isoformat(), "acilan_randevu": iptal,
                                     "sonuclar": sonuc},
                                    ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(f"Kaydedildi: {yol.relative_to(KOK)}")
    return 1 if basarisiz else 0


if __name__ == "__main__":
    sys.exit(main())
