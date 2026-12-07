"""Yapay zeka incelemesi için Juice Shop'un 'kör' kopyası (Hafta 4, araç karşılaştırması).

Silinen ipuçları (satır numaraları korunur, bulgular orijinal satırlarla karşılaştırılabilsin):
  1. Açıkları işaretleyen `vuln-code-snippet` yorumları (cevap anahtarı).
  2. Juice Shop'un "görev çözüldü mü?" kodu. Ör. aşağıdaki satır açığın adını ve sömürü koşulunu verir:
         challengeUtils.solveIf(challenges.passkeySignatureChallenge, () => !verification.verified)
     - Satır bir görev ifadesiyle BAŞLIYORSA (görev çağrısı, görev fonksiyonu tanımı, import, verify
       ara katmanı) ifadenin tamamı, çok satırlıysa parantezler kapanana kadar, boş satıra çevrilir.
     - Başka her yerde (if koşulu, atama, üçlü ifade) sadece görev kontrolü nötrleştirilir, uygulama kodu kalır:
         if (utils.isChallengeEnabled(challenges.rceChallenge)) {  ->  if (true) {
         const id = !utils.isChallengeEnabled(challenges.x) ? Number(p) : trunc(p)  ->  !true ? ...
     - Kalan görev adları (`...Challenge`, `challenges.x`, `solveXyz`) `x` olur.

Kapsam, cevap anahtarına bakmadan bir kuralla seçilir: sunucu tarafı TypeScript, yani server.ts,
routes/*.ts, models/*.ts, lib/*.ts. Görev altyapısı (puan, ipucu, kod-düzeltme ve doğrulama dosyaları)
uygulama kodu değil, hariç. Ön yüz ve altyapı (Docker, Terraform) dosyaları kapsam dışı.

Kontroller: satır sayısı değişmez; kopyada ipucu kalmaz; işaretli bir açık satırı boşaltılmaz.
Dosya listesi <hedef>/../kor_dosyalar.txt; compare_results.py --kapsam bunu "ortak kapsam" yapar.

Kullanım: python scripts/juice_shop_kor_kopya.py <juice-shop/kaynak> <hedef/kor>
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import compare_results as cr  # noqa: E402

ALTYAPI = {"lib/challengeUtils.ts", "lib/codingChallenges.ts", "lib/antiCheat.ts", "lib/accuracy.ts",
           "routes/verify.ts", "routes/vulnCodeSnippet.ts", "routes/vulnCodeFixes.ts",
           "models/challenge.ts", "models/challengeDependency.ts", "models/hint.ts"}
ISARET = re.compile(r"\s*(//|#|<!--)\s*vuln-code-snippet\b.*$")
# Görev kodu belirtileri. expectedChallenge WebAuthn'un kendi alanı, görevle ilgisi yok.
IPUCU = re.compile(r"challengeUtils|solveIf|isChallengeEnabled|\bchallenges\.\w+|\bverify\.\w+"
                   r"|\b(?!expectedChallenge\b)\w*Challenges?\b|\bsolve[A-Z]\w*")
GOREV_IFADESI = re.compile(
    r"^\s*(?:await\s+|void\s+)?(?:challengeUtils\.|solveIf|verify\w*\.|solve[A-Z]\w*\s*\(|\w*Challenges?\s*\("
    r"|(?:export\s+)?(?:async\s+)?function\s+(?:\w*Challenges?\w*|solve[A-Z]\w*)|import\b"
    r"|app\.\w+\(.*\bverify\.)")
KONTROL_CAGRISI = re.compile(r"(?:challengeUtils\.\w+|utils\.isChallengeEnabled)\([^()]*\)")
ACAN, KAPAYAN = "([{", ")]}"


def dosyalar(kaynak: Path) -> list[str]:
    liste = ["server.ts"]
    for klasor in ("routes", "models", "lib"):
        liste += sorted(f"{klasor}/{p.name}" for p in (kaynak / klasor).glob("*.ts"))
    return [d for d in liste if d not in ALTYAPI]


def temizle(satirlar: list[str]) -> tuple[list[str], set[int]]:
    """Döner: (yeni satırlar, tamamen boşaltılan satır numaraları)."""
    yeni = [ISARET.sub("", s) for s in satirlar]
    bos, i = set(), 0
    while i < len(yeni):
        if not IPUCU.search(yeni[i]):
            i += 1
        elif not GOREV_IFADESI.match(yeni[i]):           # koşul/atama: kontrolü nötrleştir, kodu bırak
            s = KONTROL_CAGRISI.sub("true", yeni[i])
            yeni[i] = IPUCU.sub("x", s)
            i += 1
        else:                                            # görev ifadesini (parantezler kapanana kadar) sil
            denge = 0
            while i < len(yeni):
                denge += sum(yeni[i].count(c) for c in ACAN) - sum(yeni[i].count(c) for c in KAPAYAN)
                yeni[i] = ""
                bos.add(i + 1)
                i += 1
                if denge <= 0:
                    break
    return yeni, bos


def main(argv: list[str]) -> int:
    kaynak, hedef = Path(argv[1]).resolve(), Path(argv[2]).resolve()
    if not (kaynak / "server.ts").is_file():
        sys.exit(f"{kaynak} bir Juice Shop klasörü değil")
    if hedef == kaynak or kaynak.is_relative_to(hedef) or (hedef / "package.json").exists():
        sys.exit(f"hedef güvenli değil (kaynağı silebilir): {hedef}")
    acik_satir = {(k.dosya, s) for ks in cr.cevap_anahtari(kaynak).values() for k in ks for s in k.satirlar}
    if hedef.exists():
        shutil.rmtree(hedef)
    liste, isaret, silinen, hatalar = dosyalar(kaynak), 0, 0, []
    for d in liste:
        satirlar = (kaynak / d).read_bytes().decode("utf-8").split("\n")
        yeni, bos = temizle(satirlar)
        if len(yeni) != len(satirlar):
            hatalar.append(f"{d}: satır sayısı değişti")
        hatalar += [f"{d}:{n} işaretli açık satırı silindi" for n in sorted(bos) if (d, n) in acik_satir]
        hatalar += [f"{d}:{n} ipucu kaldı" for n, s in enumerate(yeni, 1) if IPUCU.search(s)]
        isaret += sum(ISARET.search(s) is not None for s in satirlar)
        silinen += len(bos)
        (hedef / d).parent.mkdir(parents=True, exist_ok=True)
        (hedef / d).write_bytes("\n".join(yeni).encode("utf-8"))
    (hedef.parent / "kor_dosyalar.txt").write_bytes(("\n".join(liste) + "\n").encode("utf-8"))  # LF
    toplam = sum(len((hedef / d).read_bytes().split(b"\n")) for d in liste)
    print(f"{len(liste)} dosya, {toplam} satır; {isaret} işaret yorumu ve {silinen} görev satırı silindi")
    for h in hatalar:
        print("HATA:", h)
    return 1 if hatalar else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
