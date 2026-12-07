#!/usr/bin/env bash
# OWASP Juice Shop üzerinde statik güvenlik taramaları (Hafta 4, araç karşılaştırması).
# Rapor: docs/juice-shop-karsilastirma.md. Karşılaştırma: tools/compare_results.py
#
# Hazırlık (bir kez, repo DIŞINDA; Juice Shop kodu hiç çalıştırılmaz, npm install yapılmaz):
#   git -c core.symlinks=false clone --depth 1 --branch v20.5.0 https://github.com/juice-shop/juice-shop.git "$JS_CALISMA/kaynak"
#   (etiket taşınabilir: betik her çalıştırmada HEAD'in beklenen commit olduğunu kontrol eder)
#   CodeQL: codeql-bundle-javascript-linux64.tar.zst (codeql-bundle-v2.27.6), SHA-256 GitHub'ın verdiğiyle
#   karşılaştırılıp 'codeql_arac' Docker birimine açılır (rapordaki "Tekrar üretmek" bölümü).
# Kullanım: bash scripts/juice_shop_tara.sh semgrep|trivy|trivy-dev|osv|gitleaks|codeql
# Güvenlik: kaynak her konteynere salt okunur (:ro) bağlanır; imajlar özetle (digest) sabit; ağ gerekmeyen
# araçlar (Gitleaks, CodeQL) --network none ile çalışır. Trivy 0.69.4-0.69.6 kötü amaçlıydı
# (GHSA-69fq-xp46-6x23); burada 0.77.0, Docker Hub ve GHCR özetleri aynı.
set -euo pipefail
export MSYS_NO_PATHCONV=1
CALISMA="${JS_CALISMA:-C:/projeler/juice-shop-calisma}"   # Juice Shop çalışma klasörü (repo dışında)
K="$CALISMA/kaynak"
C="$CALISMA/cikti"
mkdir -p "$C"
JS_COMMIT="ab1f9935be5aaaaab0e9f9cfe5daf6f237764f23"   # Juice Shop v20.5.0
[ "$(git -C "$K" rev-parse HEAD)" = "$JS_COMMIT" ] || { echo "Juice Shop commit'i beklenen değil"; exit 3; }
SEMGREP="semgrep/semgrep@sha256:6b9720fe4840fd9469f9189ce61a8cfa5ff6200c786e7ef5a822c3ec58f880c8"
TRIVY="aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
OSV="ghcr.io/google/osv-scanner@sha256:a70ffffc2bfd33482953e5d6b64c6fcdb30239717a07b0f0d3ab2859ce3e4cde"
GITLEAKS="ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"  # v8.30.1

case "${1:-}" in
  semgrep)
    # Kural paketi p/default çalışma anında registry'den indirilir (ağ gerekli) ve SABİT DEĞİL: imaj özeti
    # motoru sabitler, kuralları değil; sonuçlar zamanla değişebilir. Telemetri kapalı.
    docker run --rm -v "$K:/src:ro" -v "$C:/out" -w /src "$SEMGREP" \
      semgrep scan --config p/default --metrics off --sarif --output /out/semgrep.sarif \
      --timeout 60 --max-target-bytes 2000000 --quiet ;;
  trivy)
    # Ağ sadece açık veritabanını indirmek için.
    docker run --rm -v "$K:/src:ro" -v "$C:/out" -v trivy_cache:/root/.cache "$TRIVY" \
      fs --scanners vuln,secret,misconfig --format sarif --output /out/trivy.sarif --quiet /src ;;
  trivy-dev)
    # Trivy npm geliştirme bağımlılıklarını varsayılan olarak atlar; OSV-Scanner ile adil karşılaştırma için.
    docker run --rm -v "$K:/src:ro" -v "$C:/out" -v trivy_cache:/root/.cache "$TRIVY" \
      fs --scanners vuln --include-dev-deps --format sarif --output /out/trivy_dev.sarif --quiet /src ;;
  osv)
    docker run --rm -v "$K:/src:ro" -v "$C:/out" "$OSV" \
      scan source --format sarif --output-file /out/osv.sarif -r /src || [ $? -eq 1 ] ;;  # 1 = açık bulundu
  gitleaks)
    docker run --rm --network none -v "$K:/src:ro" -v "$C:/out" "$GITLEAKS" \
      dir /src --redact --report-format sarif --report-path /out/gitleaks.sarif --exit-code 0 ;;
  codeql)
    # Veritabanı ve analiz ağsız; sorgular pakette hazır. İmaj: node:24-slim (TypeScript ayrıştırıcısı Node ister).
    docker run --rm --network none -v "$K:/src:ro" -v "$C:/out" -v codeql_arac:/opt:ro node@sha256:f3690d9da7fcdea20facb2f14f08cbd0f6e442164d8b4bae44f11e850597b48f bash -c '
      /opt/codeql/codeql database create /tmp/db --language=javascript-typescript --source-root /src --ram=6000 --threads=0 --overwrite >/out/codeql_log.txt 2>&1 &&
      /opt/codeql/codeql database analyze /tmp/db codeql/javascript-queries:codeql-suites/javascript-security-extended.qls \
        --format=sarif-latest --output=/out/codeql.sarif --ram=6000 --threads=0 >>/out/codeql_log.txt 2>&1' ;;
  *) echo "bilinmeyen: ${1:-}"; exit 2 ;;
esac
echo "$1 bitti"
