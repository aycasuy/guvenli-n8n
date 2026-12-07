"""Güvenlik araçlarının çıktılarını (SARIF / JSON) bir "cevap anahtarı"na göre karşılaştırır (Hafta 4).

Cevap anahtarı: OWASP Juice Shop kaynak kodundaki işaretler. Açıklı satırlar yorumla işaretlidir:
    const q = "SELECT ... " + req.body.email  // vuln-code-snippet vuln-line loginAdminChallenge
Her işaretli açık bir "challenge"tır. Açık satır kümesi BİREBİR aynı olan challenge'lar tek açık sayılır
(ör. üç login challenge'ı aynı SQL satırında). Kısmen örtüşenler (ör. {16, 18} ve {18, 20}) ayrı açıktır ve
ortak satıra düşen tek bir bulgu ikisini de "bulabilir"; hangisinden bahsettiği elle değerlendirmeyle
(--elle) ayrılır. Bir araç, bulgusu işaretli satıra denk gelirse onu "buldu" sayılır (tam isabet);
aynı blokta ve işaretli satırın YAKIN_PAY satır yakınındaysa "yakın" sayılır.

Neyi ölçer, neyi ölçemez:
  - İşaretli açıklardan kaçını bulduğunu (yakalama) ölçer.
  - İşaretli satır dışındaki bulgular YANLIŞ ALARM SAYILMAZ: Juice Shop'ta işaretlenmemiş gerçek açıklar da
    var. Bunlar "doğrulanmamış" diye ayrıca sayılır.
  - Bağımlılık tarayıcıları (Trivy, OSV-Scanner) satır değil paket bildirir; onlar birbirleriyle
    karşılaştırılır: (paket, açık kimliği) çiftleri. Kimlik CVE varsa CVE, yoksa GHSA, yoksa NSWG.
    Aynı paketin farklı sürümleri ve iki kilit dosyasındaki tekrarları tek çift sayılır.

Girdi biçimleri:
  *.sarif      SARIF 2.1 (Semgrep, CodeQL, Gitleaks, Trivy, OSV-Scanner)
  *.json       Basit liste: [{"dosya": "routes/login.ts", "satir": 34, "bitis": 34, "baslik": "..."}]
               (yapay zeka incelemesi bu biçimde yazar)

Kullanım:
  python tools/compare_results.py --kaynak ../juice-shop-calisma/kaynak \\
      --arac Semgrep=cikti/semgrep.sarif --arac CodeQL=cikti/codeql.sarif --arac "Yapay zeka=cikti/ai.json" \\
      --kapsam cikti/kor_dosyalar.txt --elle elle.json --md rapor.md --json ozet.json

Bağımlılığı yoktur (sadece standart kütüphane).
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

# Yorum işaretinden sonra gelmeli (//, #, <!--); "Challenge" ile biten adlar. Koddaki düzenli
# ifadeler (ör. `vuln-code-snippet start.*`) bu kalıba uymaz.
ISARET = re.compile(r"(?://|#|<!--)\s*vuln-code-snippet\s+(start|end|vuln-line)\s+((?:\w+Challenge\b\s*)+)")
MAKS_ARALIK = 10       # satır; daha geniş bir bulgu aralığı "tam isabet" sayılmaz
YAKIN_PAY = 15         # satır; blok bütün dosyayı kapsayabildiği için "yakın" işaretli satıra yakınlıkla sınırlı
HARIC_KLASOR = {"node_modules", "test", "codefixes"}
UZANTI = {".ts", ".js", ".yml", ".yaml", ".tf", ".sol", ".html"}
PAKET = re.compile(r"Package:?\s*'?([@\w./-]+?)@?'?\s*(?:\n\s*Installed Version:\s*|@)([\w.+-]+)")
KIMLIK = re.compile(r"\b(CVE-\d{4}-\d+|GHSA(?:-[0-9a-z]{4}){3}|NSWG-ECO-\d+)\b", re.IGNORECASE)


@dataclass
class Konum:
    dosya: str
    satirlar: set[int] = field(default_factory=set)
    bloklar: list[tuple[int, int]] = field(default_factory=list)   # aynı dosyada birden fazla blok olabilir

    def yakininda(self, b: "Bulgu") -> bool:
        """Bulgu bir blokla kesişiyor ve bir işaretli satıra YAKIN_PAY satırdan yakın mı?"""
        return (any(b.son >= bas and b.bas <= son for bas, son in self.bloklar)
                and any(b.son >= s - YAKIN_PAY and b.bas <= s + YAKIN_PAY for s in self.satirlar))


@dataclass
class Bulgu:
    dosya: str
    bas: int
    son: int
    kural: str
    mesaj: str = ""


def _goreli(uri: str) -> str:
    """SARIF adresini depo-göreli yola çevirir: file:///src/routes/a.ts -> routes/a.ts

    /src/ taramaların konteynerdeki bağlama noktası (scripts/juice_shop_tara.sh). Göreli "src/..." korunur.
    """
    u = unquote(uri).replace("\\", "/")
    for on in ("file://", "/src/", "./"):
        if u.startswith(on):
            u = u[len(on):]
    return u.lstrip("/")


def cevap_anahtari(kaynak: Path) -> dict[str, list[Konum]]:
    """{challenge: [Konum, ...]}. Aynı challenge birden fazla dosyada işaretli olabilir."""
    anahtar: dict[str, dict[str, Konum]] = {}
    for yol in sorted(kaynak.rglob("*")):
        goreli = yol.relative_to(kaynak)
        if (yol.suffix not in UZANTI or not yol.is_file()
                or any(p.startswith(".") or p in HARIC_KLASOR for p in goreli.parts[:-1])):
            continue
        dosya = goreli.as_posix()
        satirlar = yol.read_bytes().decode("utf-8", errors="replace").split("\n")
        acik: dict[str, int] = {}
        for no, satir in enumerate(satirlar, 1):
            for tur, adlar in ISARET.findall(satir):
                for ad in adlar.split():
                    k = anahtar.setdefault(ad, {}).setdefault(dosya, Konum(dosya))
                    if tur == "start":
                        acik[ad] = no
                    elif tur == "end":
                        k.bloklar.append((acik.pop(ad, 1), no))
                    else:
                        k.satirlar.add(no)
        for ad, bas in acik.items():          # "end" işareti olmayan blok dosya sonuna kadar
            anahtar[ad][dosya].bloklar.append((bas, len(satirlar)))
    # Sadece en az bir açık satırı olan konumlar girer. Açık satırları birebir aynı olan challenge'lar tek
    # açıktır (ör. üç login challenge'ı aynı SQL satırında): yoksa tek bulgu üç kez sayılırdı.
    gruplar: dict[tuple, list[str]] = {}
    for ad, d in sorted(anahtar.items()):
        imza = tuple(sorted((k.dosya, tuple(sorted(k.satirlar))) for k in d.values() if k.satirlar))
        if imza:
            gruplar.setdefault(imza, []).append(ad)
    return {" / ".join(adlar): [k for k in anahtar[adlar[0]].values() if k.satirlar]
            for adlar in sorted(gruplar.values())}


def oku(yol: Path) -> list[Bulgu]:
    veri = json.loads(yol.read_bytes().decode("utf-8-sig"))
    if isinstance(veri, list):                 # basit JSON listesi
        return [Bulgu(_goreli(b["dosya"]), int(b["satir"]), int(b.get("bitis") or b["satir"]),
                      b.get("cwe") or b.get("baslik", ""), b.get("baslik", "")) for b in veri]
    bulgular = []
    for run in veri.get("runs", []):
        for r in run.get("results", []):
            for loc in (r.get("locations") or [{}])[:1]:     # konumsuz sonuç da toplamda sayılır
                fiz = loc.get("physicalLocation", {})
                bolge = fiz.get("region", {})
                bas = int(bolge.get("startLine", 0))
                bulgular.append(Bulgu(_goreli(fiz.get("artifactLocation", {}).get("uri", "")), bas,
                                      int(bolge.get("endLine", bas)), r.get("ruleId", ""),
                                      r.get("message", {}).get("text", "")))
    return bulgular


def eslestir(anahtar: dict[str, list[Konum]], bulgular: list[Bulgu], kapsam: set[str] | None = None,
             yanlis_sebep: dict[str, str] | None = None) -> dict:
    """Her açık için 'tam' / 'sebep' / 'yakin' / None; ayrıca işaret dışı bulgu sayıları.

    tam    : bulgu işaretli satırı kapsıyor ve en fazla MAKS_ARALIK satır (geniş aralık her şeyi kapsardı)
    sebep  : satır tuttu ama elle bakınca bulgu başka bir şeyden bahsediyor (yanlis_sebep listesinde)
    yakin  : aynı blokta ve işaretli satıra YAKIN_PAY satırdan yakın (çok geniş aralıklılar dahil)

    yanlis_sebep: elle değerlendirme {challenge: gerekçe}. Challenge bazında uygulanır: o araç bu açığı
    başka bir bulguyla doğru sebeple de bulmuşsa yine düşürülür (bu veride böyle bir durum yok).
    """
    yanlis_sebep = yanlis_sebep or {}
    sonuc, isaretli_dosyalar = {}, {k.dosya for ks in anahtar.values() for k in ks}
    for ad, konumlar in anahtar.items():
        konumlar = [k for k in konumlar if kapsam is None or k.dosya in kapsam]
        if not konumlar:
            continue
        durum = None
        for k in konumlar:
            for b in (b for b in bulgular if b.dosya == k.dosya and b.bas):
                if any(b.bas <= s <= b.son for s in k.satirlar) and b.son - b.bas < MAKS_ARALIK:
                    durum = "tam"
                elif durum is None and k.yakininda(b):
                    durum = "yakin"
        if durum == "tam" and any(p in yanlis_sebep for p in ad.split(" / ")):
            durum = "sebep"
        sonuc[ad] = durum
    konumlar = [k for ks in anahtar.values() for k in ks]
    blok_disi = [b for b in bulgular if b.dosya in isaretli_dosyalar and (kapsam is None or b.dosya in kapsam)
                 and not any(b.dosya == k.dosya and b.son >= bas and b.bas <= son
                             for k in konumlar for bas, son in k.bloklar)]
    return {"challenge": sonuc, "isaretli_dosyada_blok_disi": len(blok_disi),
            "toplam_bulgu": len(bulgular), "kural_sayisi": len({b.kural for b in bulgular})}


def bagimlilik(bulgular: list[Bulgu]) -> set[tuple[str, str]]:
    """Bağımlılık bulgularını (paket, açık kimliği) çiftlerine çevirir. Kimlik: CVE > GHSA > NSWG.

    Paket ya da kimlik bulunamayan sonuçlar (Trivy'nin yapılandırma/sır bulguları gibi) atlanır; kaç tane
    atlandığı ayrıştırılamayan() ile raporlanır.
    """
    ciftler = set()
    for b in bulgular:
        m = PAKET.search(b.mesaj)
        kimlikler = sorted({k.upper() for k in KIMLIK.findall(b.kural + " " + b.mesaj)},
                           key=lambda k: (not k.startswith("CVE"), not k.startswith("GHSA"), k))
        if m and kimlikler:
            ciftler.add((m.group(1), kimlikler[0]))
    return ciftler


def ayristirilamayan(bulgular: list[Bulgu]) -> int:
    """Paket ya da açık kimliği okunamayan sonuç sayısı (bağımlılık dışı bulgular dahil)."""
    return sum(not (PAKET.search(b.mesaj) and KIMLIK.search(b.kural + " " + b.mesaj)) for b in bulgular)


def markdown(anahtar, sonuclar: dict[str, dict], kapsam_sonuc: dict[str, dict] | None, bag: dict[str, set],
             bag_ham: dict[str, tuple[int, int]] | None = None) -> str:
    araclar = list(sonuclar)
    s = ["| Araç | Toplam bulgu | Tam isabet | Satır tuttu, sebep yanlış | Yakın | Bulamadı | İşaretli dosyada blok dışı (doğrulanmamış) |",
         "|---|---|---|---|---|---|---|"]
    for a, r in sonuclar.items():
        c = list(r["challenge"].values())
        s.append(f"| {a} | {r['toplam_bulgu']} | **{c.count('tam')} / {len(c)}** | {c.count('sebep')} | "
                 f"{c.count('yakin')} | {c.count(None)} | {r['isaretli_dosyada_blok_disi']} |")
    if kapsam_sonuc:
        n = len(next(iter(kapsam_sonuc.values()))["challenge"])
        s += ["", f"**Ortak kapsam** (--kapsam listesindeki dosyalar, {n} açık): bütün araçlar aynı dosyalarda ölçülür.", "",
              "| Araç | Tam isabet | Sebep yanlış | Yakın | Bulamadı |", "|---|---|---|---|---|"]
        for a, r in kapsam_sonuc.items():
            c = list(r["challenge"].values())
            s.append(f"| {a} | **{c.count('tam')} / {n}** | {c.count('sebep')} | {c.count('yakin')} | {c.count(None)} |")
    isaret = {"tam": "✅", "sebep": "⚠️", "yakin": "🟡", None: "–"}
    s += ["", "### Açık bazında", "",
          f"✅ tam isabet, ⚠️ satır tuttu ama bulgu başka bir sorundan bahsediyor, 🟡 aynı blokta ve işaretli satıra "
          f"{YAKIN_PAY} satırdan yakın (ya da {MAKS_ARALIK}+ satırlık aralıkla), – bulamadı", "",
          "| Challenge | Dosya | " + " | ".join(araclar) + " |", "|---|---|" + "---|" * len(araclar)]
    for ad, konumlar in anahtar.items():
        dosyalar = ", ".join(sorted({f"`{k.dosya}`" for k in konumlar}))
        s.append(f"| {ad} | {dosyalar} | " + " | ".join(isaret[sonuclar[a]["challenge"].get(ad)] for a in araclar) + " |")
    if len(bag) >= 2:
        (a1, k1), (a2, k2) = list(bag.items())[:2]
        p1, p2 = {p for p, _ in k1}, {p for p, _ in k2}
        s += ["", "### Bağımlılık tarayıcıları", "",
              f"| | {a1} | {a2} | Ortak | Sadece {a1} | Sadece {a2} |", "|---|---|---|---|---|---|",
              f"| (paket, açık) çifti | {len(k1)} | {len(k2)} | {len(k1 & k2)} | {len(k1 - k2)} | {len(k2 - k1)} |",
              f"| Açıklı paket | {len(p1)} | {len(p2)} | {len(p1 & p2)} | {len(p1 - p2)} | {len(p2 - p1)} |"]
        if bag_ham:
            (h1, a1x), (h2, a2x) = bag_ham[a1], bag_ham[a2]
            s += ["", f"Ham sonuç: {a1} {h1}, {a2} {h2}. Aynı paketin farklı sürümleri ve iki kilit dosyasındaki "
                  f"tekrarlar tek çift sayıldı. Paket/kimlik okunamayan sonuç: {a1} {a1x}, {a2} {a2x}."]
    return "\n".join(s) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--kaynak", type=Path, required=True, help="Juice Shop kaynak klasörü")
    p.add_argument("--arac", action="append", default=[], help="AD=YOL (SARIF veya JSON); tekrarlanabilir")
    p.add_argument("--bagimlilik", action="append", default=[], help="AD=YOL; bağımlılık tarayıcısı (SARIF)")
    p.add_argument("--kapsam", type=Path, help="ortak kapsam: satır başına bir dosya yolu")
    p.add_argument("--elle", type=Path, help='elle değerlendirme: {"Araç": {"challengeAdı": "neden yanlış sebep"}}')
    p.add_argument("--md", type=Path, required=True)
    p.add_argument("--json", type=Path)
    a = p.parse_args(argv)

    def ciftler(liste):
        return {ad: Path(yol) for ad, yol in (x.split("=", 1) for x in liste)}

    anahtar = cevap_anahtari(a.kaynak)
    if not anahtar:
        p.error("kaynakta işaretli açık bulunamadı (yanlış klasör?)")
    bulgular = {ad: oku(yol) for ad, yol in ciftler(a.arac).items()}
    elle = json.loads(a.elle.read_text(encoding="utf-8")) if a.elle else {}
    adlar = {ad for grup in anahtar for ad in grup.split(" / ")}
    bilinmeyen = [f"{arac}/{ad}" for arac, d in elle.items() for ad in d if arac not in bulgular or ad not in adlar]
    if bilinmeyen:   # yazım hatası sessizce yok sayılmasın
        p.error(f"elle değerlendirmede bilinmeyen araç/challenge: {', '.join(bilinmeyen)}")
    sonuclar = {ad: eslestir(anahtar, b, yanlis_sebep=elle.get(ad)) for ad, b in bulgular.items()}
    kapsam = None
    if a.kapsam:
        dosyalar = {_goreli(x.strip()) for x in a.kapsam.read_text(encoding="utf-8").splitlines() if x.strip()}
        kapsam = {ad: eslestir(anahtar, b, dosyalar, elle.get(ad)) for ad, b in bulgular.items()}
    bag_bulgu = {ad: oku(yol) for ad, yol in ciftler(a.bagimlilik).items()}
    bag = {ad: bagimlilik(b) for ad, b in bag_bulgu.items()}
    bag_ham = {ad: (len(b), ayristirilamayan(b)) for ad, b in bag_bulgu.items()}

    a.md.write_bytes(markdown(anahtar, sonuclar, kapsam, bag, bag_ham).encode("utf-8"))
    if a.json:
        ozet = {"challenge_sayisi": len(anahtar), "araclar": sonuclar, "ortak_kapsam": kapsam,
                "bagimlilik": {ad: sorted(map(list, k)) for ad, k in bag.items()},
                "bagimlilik_ham": {ad: {"sonuc": h, "ayristirilamayan": x} for ad, (h, x) in bag_ham.items()}}
        a.json.write_bytes((json.dumps(ozet, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    print(f"{len(anahtar)} açık, {len(sonuclar)} araç -> {a.md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
