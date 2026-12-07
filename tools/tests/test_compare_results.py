"""compare_results.py birim testleri: küçük sahte kaynak + SARIF ile (Juice Shop gerekmez)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compare_results as cr  # noqa: E402

LOGIN = """import x
// vuln-code-snippet start loginAdminChallenge loginJimChallenge
function login(req) {
  const q = "SELECT * FROM Users WHERE email = '" + req.body.email  // vuln-code-snippet vuln-line loginAdminChallenge loginJimChallenge
  return db.query(q)
}
// vuln-code-snippet end loginAdminChallenge loginJimChallenge
const guvenli = 1
"""
ARAMA = """// vuln-code-snippet start searchChallenge
const a = 1
const b = req.query.q  // vuln-code-snippet vuln-line searchChallenge
"""   # end işareti yok: blok dosya sonuna kadar
KURALLI = """const r = /vuln-code-snippet start.*[\\r\\n]{0,2}/g  // koddaki düzenli ifade: işaret değil
"""


@pytest.fixture
def kaynak(tmp_path):
    k = tmp_path / "kaynak"
    for yol, icerik in {"routes/login.ts": LOGIN, "routes/search.ts": ARAMA, "lib/kodlama.ts": KURALLI,
                        "test/login.spec.ts": LOGIN, "data/static/codefixes/loginX.ts": LOGIN,
                        ".ai/SKILL.ts": LOGIN}.items():
        (k / yol).parent.mkdir(parents=True, exist_ok=True)
        (k / yol).write_bytes(icerik.encode("utf-8"))
    return k


def sarif(tmp_path, ad, sonuclar):
    """sonuclar: [(uri, satir, bitis, kural, mesaj)]"""
    veri = {"runs": [{"tool": {"driver": {"name": ad}}, "results": [
        {"ruleId": kural, "message": {"text": mesaj}, "locations": [{"physicalLocation": {
            "artifactLocation": {"uri": uri}, "region": {"startLine": s, "endLine": e} if s else {}}}]}
        for uri, s, e, kural, mesaj in sonuclar]}]}
    p = tmp_path / f"{ad}.sarif"
    p.write_text(json.dumps(veri), encoding="utf-8")
    return p


def test_cevap_anahtari_gruplar_ve_haric_klasorler(kaynak):
    a = cr.cevap_anahtari(kaynak)
    # Aynı satırı paylaşan iki challenge tek açık; test/, codefixes/, .ai/ ve koddaki regex sayılmaz.
    assert list(a) == ["loginAdminChallenge / loginJimChallenge", "searchChallenge"]
    login = a["loginAdminChallenge / loginJimChallenge"][0]
    assert (login.dosya, login.satirlar, login.bloklar) == ("routes/login.ts", {4}, [(2, 7)])
    arama = a["searchChallenge"][0]
    assert arama.bloklar == [(1, 4)]     # end yok -> dosya sonu


def test_eslestirme_tam_yakin_yok(kaynak, tmp_path):
    a = cr.cevap_anahtari(kaynak)
    b = cr.oku(sarif(tmp_path, "x", [
        ("file:///src/routes/login.ts", 4, 5, "sqli", ""),        # tam isabet
        ("/src/routes/search.ts", 2, 2, "baska", ""),             # aynı blok, işaretli satır değil
        ("routes/login.ts", 8, 8, "gurultu", ""),                 # işaretli dosyada blok dışı
        ("lib/kodlama.ts", 1, 1, "regex", ""),                    # işaretsiz dosya
    ]))
    r = cr.eslestir(a, b)
    assert r["challenge"] == {"loginAdminChallenge / loginJimChallenge": "tam", "searchChallenge": "yakin"}
    assert r["isaretli_dosyada_blok_disi"] == 1 and r["toplam_bulgu"] == 4 and r["kural_sayisi"] == 4


def test_cok_satirli_bulgu_isaretli_satiri_kapsarsa_tam(kaynak, tmp_path):
    a = cr.cevap_anahtari(kaynak)
    r = cr.eslestir(a, cr.oku(sarif(tmp_path, "x", [("routes/login.ts", 3, 6, "k", "")])))
    assert r["challenge"]["loginAdminChallenge / loginJimChallenge"] == "tam"


def test_tam_isabet_yakindan_once_gelir_sira_onemsiz(kaynak, tmp_path):
    a = cr.cevap_anahtari(kaynak)
    r = cr.eslestir(a, cr.oku(sarif(tmp_path, "x", [("routes/search.ts", 3, 3, "k", ""),
                                                     ("routes/search.ts", 2, 2, "k", "")])))
    assert r["challenge"]["searchChallenge"] == "tam"


def test_kapsam_disindaki_aciklar_sayilmaz(kaynak, tmp_path):
    a = cr.cevap_anahtari(kaynak)
    r = cr.eslestir(a, [], kapsam={"routes/search.ts"})
    assert r["challenge"] == {"searchChallenge": None}


def test_basit_json_bicimi(kaynak, tmp_path):
    p = tmp_path / "ai.json"
    p.write_bytes(json.dumps([{"dosya": "routes/login.ts", "satir": 4, "cwe": "CWE-89", "baslik": "SQLi"}]).encode())
    b = cr.oku(p)
    assert (b[0].dosya, b[0].bas, b[0].son) == ("routes/login.ts", 4, 4)
    assert cr.eslestir(cr.cevap_anahtari(kaynak), b)["challenge"]["loginAdminChallenge / loginJimChallenge"] == "tam"


def test_satirsiz_bulgu_eslesmez(kaynak, tmp_path):
    r = cr.eslestir(cr.cevap_anahtari(kaynak), cr.oku(sarif(tmp_path, "x", [("routes/login.ts", 0, 0, "k", "")])))
    assert set(r["challenge"].values()) == {None}


def test_bagimlilik_osv_ve_trivy_mesajlari():
    osv = cr.Bulgu("package-lock.json", 0, 0, "CVE-2026-1",
                   "Package 'tar@6.2.1' is vulnerable to 'CVE-2026-1' (also known as 'GHSA-aaaa-bbbb-cccc').")
    osv_ghsa = cr.Bulgu("package-lock.json", 0, 0, "GHSA-xxxx-yyyy-zzzz",
                        "Package '@scope/pkg@1.0.0' is vulnerable to 'GHSA-xxxx-yyyy-zzzz'.")
    trivy = cr.Bulgu("package-lock.json", 1, 1, "GHSA-aaaa-bbbb-cccc",
                     "Package: tar\nInstalled Version: 6.2.1\nVulnerability CVE-2026-1\nSeverity: HIGH")
    assert cr.bagimlilik([osv, osv_ghsa]) == {("tar", "CVE-2026-1"), ("@scope/pkg", "GHSA-XXXX-YYYY-ZZZZ")}
    assert cr.bagimlilik([trivy]) == {("tar", "CVE-2026-1")}     # aynı açık, farklı kural kimliği


def test_main_rapor_uretir(kaynak, tmp_path):
    s = sarif(tmp_path, "s", [("routes/login.ts", 4, 4, "sqli", "")])
    kapsam = tmp_path / "kapsam.txt"
    kapsam.write_text("routes/login.ts\n", encoding="utf-8")
    md, js = tmp_path / "r.md", tmp_path / "r.json"
    assert cr.main(["--kaynak", str(kaynak), "--arac", f"Semgrep={s}", "--kapsam", str(kapsam),
                    "--md", str(md), "--json", str(js)]) == 0
    metin = md.read_text(encoding="utf-8")
    assert "| Semgrep | 1 | **1 / 2** | 0 | 0 | 1 | 0 |" in metin and "Ortak kapsam" in metin and "**1 / 1**" in metin
    assert json.loads(js.read_text(encoding="utf-8"))["challenge_sayisi"] == 2


def test_isaretsiz_kaynak_hata(tmp_path):
    (tmp_path / "bos").mkdir()
    with pytest.raises(SystemExit):
        cr.main(["--kaynak", str(tmp_path / "bos"), "--md", str(tmp_path / "r.md")])


def test_genis_aralik_tam_sayilmaz(kaynak, tmp_path):
    # 11 satırlık bir bulgu işaretli satırı kapsasa da "yakın": yoksa geniş aralık her açığı tutturur.
    a = cr.cevap_anahtari(kaynak)
    r = cr.eslestir(a, cr.oku(sarif(tmp_path, "x", [("routes/login.ts", 1, 11, "k", "")])))
    assert r["challenge"]["loginAdminChallenge / loginJimChallenge"] == "yakin"
    r = cr.eslestir(a, cr.oku(sarif(tmp_path, "y", [("routes/login.ts", 1, 10, "k", "")])))
    assert r["challenge"]["loginAdminChallenge / loginJimChallenge"] == "tam"


def test_elle_yanlis_sebep(kaynak, tmp_path):
    a = cr.cevap_anahtari(kaynak)
    b = cr.oku(sarif(tmp_path, "x", [("routes/login.ts", 4, 4, "rate-limit", "")]))
    # Gruptaki adlardan biri yeterli; sadece "tam" olan düşürülür.
    r = cr.eslestir(a, b, yanlis_sebep={"loginJimChallenge": "rate limit uyarısı", "searchChallenge": "x"})
    assert r["challenge"] == {"loginAdminChallenge / loginJimChallenge": "sebep", "searchChallenge": None}


# --- Bağımsız inceleme sonrası eklenenler ---------------------------------------------------------

def _yaz(k, yol, icerik):
    (k / yol).parent.mkdir(parents=True, exist_ok=True)
    (k / yol).write_bytes(icerik.encode("utf-8"))


def test_kismi_ortusen_ayri_ayni_challenge_iki_dosya_ortak_end(tmp_path):
    k = tmp_path / "k"
    # chat.ts kalıbı: iki start, tek ortak end; kısmen örtüşen satır kümeleri ayrı açık
    _yaz(k, "a.ts", "\n".join([
        "// vuln-code-snippet start aChallenge",          # 1
        "x",                                               # 2
        "// vuln-code-snippet start bChallenge",          # 3
        "y // vuln-code-snippet vuln-line aChallenge bChallenge",   # 4
        "z // vuln-code-snippet vuln-line bChallenge",    # 5
        "// vuln-code-snippet end aChallenge bChallenge", # 6
    ]))
    _yaz(k, "infra/n.tf", "# vuln-code-snippet start cChallenge\nkey # vuln-code-snippet vuln-line cChallenge\n")
    _yaz(k, "n.tf", "# vuln-code-snippet start cChallenge\nkey # vuln-code-snippet vuln-line cChallenge\n")
    a = cr.cevap_anahtari(k)
    assert set(a) == {"aChallenge", "bChallenge", "cChallenge"}
    assert a["aChallenge"][0].bloklar == [(1, 6)] and a["bChallenge"][0].bloklar == [(3, 6)]
    assert sorted(x.dosya for x in a["cChallenge"]) == ["infra/n.tf", "n.tf"]
    # Ortak satıra düşen tek bulgu ikisini de bulur (belgelenmiş kural); iki dosyadan biri yeter.
    r = cr.eslestir(a, [cr.Bulgu("a.ts", 4, 4, "k"), cr.Bulgu("n.tf", 2, 2, "k")])
    assert r["challenge"] == {"aChallenge": "tam", "bChallenge": "tam", "cChallenge": "tam"}


def test_ayni_dosyada_iki_blok_ikisi_de_tutulur(tmp_path):
    k = tmp_path / "k"
    _yaz(k, "a.ts", "\n".join(
        ["// vuln-code-snippet start aChallenge", "x // vuln-code-snippet vuln-line aChallenge",
         "// vuln-code-snippet end aChallenge"] + ["."] * 40 +
        ["// vuln-code-snippet start aChallenge", "y // vuln-code-snippet vuln-line aChallenge",
         "// vuln-code-snippet end aChallenge"]))
    konum = cr.cevap_anahtari(k)["aChallenge"][0]
    assert konum.bloklar == [(1, 3), (44, 46)] and konum.satirlar == {2, 45}


def test_yakin_isaretli_satira_uzaklikla_sinirli(tmp_path):
    k = tmp_path / "k"
    _yaz(k, "n.tf", "# vuln-code-snippet start cChallenge\n" + ".\n" * 98 + "key # vuln-code-snippet vuln-line cChallenge\n")
    a = cr.cevap_anahtari(k)       # blok bütün dosya (1-101), işaretli satır 100
    assert cr.eslestir(a, [cr.Bulgu("n.tf", 5, 5, "k")])["challenge"]["cChallenge"] is None
    assert cr.eslestir(a, [cr.Bulgu("n.tf", 90, 90, "k")])["challenge"]["cChallenge"] == "yakin"


def test_konumsuz_sarif_sonucu_sayilir_ve_eslesmez(tmp_path):
    p = tmp_path / "x.sarif"
    p.write_text(json.dumps({"runs": [{"results": [
        {"ruleId": "r1", "message": {"text": "m"}},
        {"ruleId": "r2", "locations": [{"physicalLocation": {"artifactLocation": {"uri": "file:///src/routes/a%20b.ts"}}}]},
        {"ruleId": "r3", "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/app/x.ts"}}}]},
    ]}]}), encoding="utf-8")
    b = cr.oku(p)
    assert [(x.dosya, x.bas) for x in b] == [("", 0), ("routes/a b.ts", 0), ("src/app/x.ts", 0)]


def test_blok_disi_kapsamla(kaynak):
    a = cr.cevap_anahtari(kaynak)
    b = [cr.Bulgu("routes/login.ts", 8, 8, "k"), cr.Bulgu("routes/search.ts", 2, 2, "k")]
    assert cr.eslestir(a, b)["isaretli_dosyada_blok_disi"] == 1
    assert cr.eslestir(a, b, kapsam={"routes/search.ts"})["isaretli_dosyada_blok_disi"] == 0


def test_bagimlilik_nswg_ve_kapsamli_paket_ve_ayristirilamayan():
    nswg = cr.Bulgu("package-lock.json", 1, 1, "NSWG-ECO-17",
                    "Package: jsonwebtoken\nInstalled Version: 0.4.0\nVulnerability NSWG-ECO-17\nSeverity: HIGH")
    kapsamli = cr.Bulgu("package-lock.json", 1, 1, "CVE-2026-9",
                        "Package: @angular/core\nInstalled Version: 19.0.0\nVulnerability CVE-2026-9")
    ayar = cr.Bulgu("main.tf", 3, 3, "AWS-0124", "Security group rule does not have a description.")
    assert cr.bagimlilik([nswg, kapsamli, ayar]) == {("jsonwebtoken", "NSWG-ECO-17"), ("@angular/core", "CVE-2026-9")}
    assert cr.ayristirilamayan([nswg, kapsamli, ayar]) == 1


def test_elle_bilinmeyen_anahtar_hata(kaynak, tmp_path):
    s = sarif(tmp_path, "s", [])
    elle = tmp_path / "elle.json"
    elle.write_text(json.dumps({"Semgrep": {"logniAdminChallenge": "yazım hatası"}}), encoding="utf-8")
    with pytest.raises(SystemExit):
        cr.main(["--kaynak", str(kaynak), "--arac", f"Semgrep={s}", "--elle", str(elle), "--md", str(tmp_path / "r.md")])


def test_bagimlilik_tablosu_markdown(kaynak, tmp_path):
    t = sarif(tmp_path, "t", [("package-lock.json", 1, 1, "CVE-2026-1", "Package: tar\nInstalled Version: 6\nVulnerability CVE-2026-1")])
    o = sarif(tmp_path, "o", [("file:///src/package-lock.json", 0, 0, "CVE-2026-1", "Package 'tar@6' is vulnerable to 'CVE-2026-1'."),
                              ("file:///src/package-lock.json", 0, 0, "CVE-2026-2", "Package 'zod@4' is vulnerable to 'CVE-2026-2'.")])
    md = tmp_path / "r.md"
    cr.main(["--kaynak", str(kaynak), "--bagimlilik", f"Trivy={t}", "--bagimlilik", f"OSV={o}", "--md", str(md)])
    metin = md.read_text(encoding="utf-8")
    assert "| (paket, açık) çifti | 1 | 2 | 1 | 0 | 1 |" in metin and "Ham sonuç: Trivy 1, OSV 2" in metin


# --- scripts/juice_shop_kor_kopya.py ---------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import juice_shop_kor_kopya as kor  # noqa: E402


def test_kor_kopya_temizle():
    satirlar = [
        "const q = 'SELECT ' + email // vuln-code-snippet vuln-line loginAdminChallenge",
        "challengeUtils.solveIf(challenges.loginAdminChallenge, () => {",
        "  return user.id === users.admin.id",
        "})",
        "if (utils.isChallengeEnabled(challenges.rceChallenge)) {",
        "  vm.runInContext(code)",
        "}",
        "await solvePasskeyHijack(user, verified)",
        "const options = { expectedChallenge: decoded.challenge }",
        "const r = /vuln-code-snippet start.*/g",
        "const id = !utils.isChallengeEnabled(challenges.noSqlCommandChallenge) ? Number(p) : trunc(p, 40)",
    ]
    yeni, bos = kor.temizle(satirlar)
    assert len(yeni) == len(satirlar) and bos == {2, 3, 4, 8}
    assert yeni[0] == "const q = 'SELECT ' + email"                 # işaret yorumu gitti, kod kaldı
    assert yeni[4] == "if (true) {" and yeni[5] == "  vm.runInContext(code)"   # blok içi uygulama kodu kaldı
    assert yeni[8] == satirlar[8]                                    # WebAuthn alanı görev ipucu değil
    assert yeni[9] == satirlar[9]                                    # koddaki regex işaret değil
    assert yeni[10] == "const id = !true ? Number(p) : trunc(p, 40)"   # atama silinmez (inceleme bulgusu)
    assert not any(kor.IPUCU.search(x) for x in yeni)


def test_kor_kopya_hedef_kaynagi_silemez(tmp_path):
    k = tmp_path / "kaynak"
    _yaz(k, "server.ts", "x\n")
    _yaz(k, "package.json", "{}")
    for hedef in (k, tmp_path):
        with pytest.raises(SystemExit):
            kor.main(["", str(k), str(hedef)])
    assert (k / "server.ts").exists()
