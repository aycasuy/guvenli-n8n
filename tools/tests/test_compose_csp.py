"""docker-compose.yml'deki n8n panel CSP'si gevşetilmesin diye.

Politika tarayıcıda elle denendi (SECURITY.md, CSP bölümü); bu test sadece metnin
yanlışlıkla zayıflatılmasını yakalar: eksik yönerge, joker karakter, satır içi script.
"""
import re
from pathlib import Path

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"


def _politika() -> dict[str, list[str]]:
    eslesme = re.search(r'^\s*N8N_CONTENT_SECURITY_POLICY:\s*"([^"]+)"\s*$', COMPOSE.read_text(encoding="utf-8"), re.M)
    assert eslesme, "N8N_CONTENT_SECURITY_POLICY docker-compose.yml'de yok"
    yonergeler = {}
    for parca in eslesme.group(1).split(";"):
        ad, *degerler = parca.split()
        assert ad not in yonergeler, f"{ad} iki kez yazılmış"
        yonergeler[ad] = degerler
    return yonergeler


def test_temel_yonergeler_kendi_adresine_kilitli():
    p = _politika()
    for ad in ["default-src", "style-src", "img-src", "font-src", "worker-src", "frame-src", "form-action"]:
        assert p[ad][0] == "'self'", ad
    assert p["object-src"] == ["'none'"] and p["base-uri"] == ["'none'"]
    assert p["frame-ancestors"] in (["'self'"], ["'none'"])


def test_script_sadece_nonce_ile():
    script = _politika()["script-src"]
    assert "<nonce>" in script and "'strict-dynamic'" in script
    assert "'unsafe-inline'" not in script


def test_joker_ve_genis_kaynak_yok():
    for ad, degerler in _politika().items():
        for d in degerler:
            assert d not in {"*", "http:", "https:", "ws:", "wss:"} and "*" not in d, (ad, d)


def test_dis_baglanti_sadece_surum_bildirimi():
    disari = [d for d in _politika()["connect-src"] if d.startswith(("http", "ws"))]
    assert disari == ["ws://localhost:5678", "https://api.n8n.io"]


def test_rapor_modu_kaldirildi():
    # Deneme bitti; rapor modu açık kalırsa ikinci başlık gönderilir ama hiçbir şey engellenmez.
    assert not re.search(r"^\s*N8N_CONTENT_SECURITY_POLICY_REPORT_ONLY:", COMPOSE.read_text(encoding="utf-8"), re.M)
