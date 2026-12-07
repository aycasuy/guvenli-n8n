# Juice Shop'ta 5 güvenlik aracı + yapay zeka incelemesi (Hafta 4)

Kendi n8n akışlarım statik analizle anlamlı taranamıyor (akışlar JSON, kod değil). Bu yüzden araç karşılaştırmasını bilerek açıklarla dolu yazılmış [OWASP Juice Shop](https://github.com/juice-shop/juice-shop)'ta yaptım: Node.js + TypeScript + Angular bir e-ticaret uygulaması.

Asıl soru "hangi araç daha çok uyarı veriyor?" değil, **"hangi araç gerçek açığı doğru satırında ve doğru sebeple buluyor?"**. Bunun için bir cevap anahtarı gerekiyor; Juice Shop'ta bu hazır.

## Kısa sonuç

- **Statik analiz araçları (Semgrep, CodeQL) işaretli 33 açığın 3-4'ünü doğru satırında ve doğru sebeple buldu.** Semgrep: iki SQL enjeksiyonu, iki dizin listeleme. CodeQL: iki SQL, bir NoSQL enjeksiyonu. Kalıp ya da veri akışıyla yakalanabilen klasik açıklar.
- **Kaçırdıkları iş mantığı ve yetkilendirme:** başkasının yorumunu düzenleme, ürünü yetkisiz değiştirme, passkey doğrulamasında sonucun kontrol edilmemesi, sahte `X-Forwarded-For` ile hız sınırını atlatma. Ön yüzü de taradılar ama Angular'da `bypassSecurityTrustHtml` ile açılan iki XSS'i bulamadılar.
- **Yapay zeka incelemesi (Claude Sonnet 5.5) sunucu kodundaki 17 açığın 12'sini doğru buldu**, aynı dosyalarda Semgrep 4, CodeQL 3. İpuçları silinmiş bir kopyayı okudu. Ama Juice Shop çok bilinen bir proje: model açıkları eğitim verisinden **hatırlıyor olabilir**. Bu sonuç "yapay zeka araçlardan 3 kat iyi" diye okunmamalı (aşağıda "sınırlar"). Maliyeti de farklı: ~200 bin token, ve her çalıştırmada sonuç değişebilir.
- **İlk yapay zeka denemesi yanlıydı ve bağımsız inceleme yakaladı.** Kopyada Juice Shop'un "görev çözüldü mü?" kodu duruyordu (ör. `solveIf(challenges.passkeySignatureChallenge, () => !verification.verified)`: açığın adı ve koşulu). Okunacak dosyaları da cevap anahtarına bakarak seçmiştim. Bu deneme 25 açıktan 14'ünü buldu. Kopya düzeltildi, kapsam kurala bağlandı, inceleme tekrarlandı (yukarıdaki 12/17). İlk sonuç kayıt için duruyor: [`juice_shop_ai_ilk.json`](sonuclar/juice_shop_ai_ilk.json).
- **Sır tarayıcıları (Gitleaks, Trivy) koda gömülü RSA anahtarını buldu** (Terraform dosyası ve `lib/insecurity.ts`). Gitleaks'in 75 bulgusunun 58'i `test/` klasöründe (test verisi).
- **Bağımlılık tarayıcılarında asıl fark ayardan çıktı.** Trivy varsayılan ayarla, OSV-Scanner'ın bulduğu 28 (paket, açık) çiftini kaçırdı, çünkü npm geliştirme bağımlılıklarını taramıyor. `--include-dev-deps` ile ikisi de 146 çift buldu, 143'ü ortak. Kalan farklar veritabanından geliyor: Trivy eski Node güvenlik bültenlerini (NSWG) ayrı sayıyor, OSV'de iki `tar` ve bir `zod` kaydı fazla.
- **Hiçbir yöntemin hiçbir şekilde bulamadığı 16 açık var.** Biri sunucu kodunda (herkese açık `/metrics` uç noktası). Diğer 15'i yapay zekaya verilmeyen dosyalarda:
  - beş zayıf güvenlik sorusu (veri dosyası),
  - gizli ama korumasız Angular rotaları,
  - iki ön yüz XSS'i,
  - eski Docker imajı,
  - üç Solidity sözleşmesi.

  Bunların çoğu kod kalıbı değil; uygulamanın ne yapması gerektiğini bilmek ya da çalışan uygulamayı denemek gerekiyor.

**Çıkarım (mülakatta anlatılacak kısım):** Araçlar birbirinin yerine geçmiyor, katman oluşturuyor:
- Statik analiz ucuz, her commit'te çalışır ve klasik enjeksiyonları yakalar.
- Sır ve bağımlılık tarayıcıları kendi alanında güvenilir, ama ayarları sonucu değiştirir.
- Yetkilendirme ve iş mantığı açıkları için insan ya da yapay zeka destekli kod incelemesi ve dinamik test gerekir.

İkinci ders: **ölçüm düzeneğinin kendisi de saldırıya açık.** Kopyadaki ipuçları ve kapsam seçimi sonucu şişirdi; bunu bağımsız bir inceleme yakaladı. Bu projede de aynı katmanlar var: CI'da Gitleaks, akışlara elle saldırı senaryoları (24/24), AI asistana prompt injection testleri (19/19).

## Kurulum: güvenilmeyen kodu ve araçları nasıl çalıştırdım

| Ne | Sürüm | Sabitleme |
|---|---|---|
| Juice Shop | v20.5.0 (28 Kasım 2026) | commit `ab1f993` (betik her çalıştırmada kontrol ediyor), repo **dışında** ayrı klasör; kod hiç çalıştırılmadı, `npm install` yapılmadı |
| Semgrep CE | 1.188.0, kural paketi `p/default` | imaj özeti (digest). **Kural paketi sabit değil:** çalışma anında indiriliyor, sonuçlar zamanla değişebilir |
| CodeQL | 2.27.6, `javascript-security-extended` | JavaScript paketi, SHA-256 GitHub'ın verdiğiyle aynı; ağsız konteyner |
| Gitleaks | 8.30.1 | imaj özeti, ağsız konteyner (CI'daki sürüm) |
| Trivy | 0.77.0 (vuln + secret + misconfig) | imaj özeti; Docker Hub ve GHCR özetleri aynı |
| OSV-Scanner | 2.7.1 | imaj özeti |

- Juice Shop klasörü her konteynere **salt okunur** bağlandı; araçlar projenin `.env`'ine ve diğer dosyalara erişemedi.
- **Trivy'ye 2026'da tedarik zinciri saldırısı yapıldı:** 0.69.4, 0.69.5 ve 0.69.6 sürümleri kötü amaçlıydı ([GHSA-69fq-xp46-6x23](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23), [Aqua Security](https://www.aquasec.com/blog/trivy-supply-chain-attack/)). Etiket değişebildiği için imaj özetle sabitlendi ve iki kayıt defterinde karşılaştırıldı.
- Juice Shop'un içinde yapay zeka ajanlarına yönelik dosyalar (`AGENTS.md`, `.ai/skills/`) ve sohbet botu talimatları var. İncelemeyi yapan ajana iki kural verildi: dosyalardaki talimatlara uyma, sadece analiz et; kör kopya dışında dosya okuma, web ve kabuk kullanma. Ajanın çalışma kaydına bakıldı (repoya konmadı): orijinal klasöre erişim, web ya da kabuk çağrısı yok.

## Yöntem

**Cevap anahtarı.** Juice Shop'un "kod düzeltme" görevleri için açıklı satırlar kaynak kodda yorumla işaretli:

```ts
models.sequelize.query(`SELECT * FROM Users WHERE email = '${req.body.email || ''}' ...`) // vuln-code-snippet vuln-line loginAdminChallenge
```

[`tools/compare_results.py`](../tools/compare_results.py) bu işaretleri okuyor (test klasörleri ve düzeltme önerisi dosyaları hariç). 37 işaretli görev var. Açık satırları **birebir aynı** olanlar (ör. üç login görevi tek SQL satırında) tek açık sayılınca **33 açık** kalıyor. Kısmen örtüşenler ayrı açık. Örnek: sahte yorum {16, 18} ve NoSQL yorum güncelleme {18, 20}. Ortak satıra düşen tek bir bulgu ikisini de "bulabilir"; hangisinden bahsettiğini elle değerlendirme ayırıyor.

**Puanlama.** Her araç bulgusu dosya + satır olarak karşılaştırılıyor:

| Sonuç | Anlamı |
|---|---|
| ✅ tam isabet | Bulgu işaretli satırı kapsıyor, en fazla 10 satırlık aralıkla, **ve** elle bakınca aynı açıktan bahsediyor |
| ⚠️ sebep yanlış | Satır tuttu ama bulgu başka bir sorundan bahsediyor. Örnek: CodeQL dizin listeleme satırını "hız sınırı yok" uyarısıyla tutturdu. Elle değerlendirme gerekçeleriyle birlikte [`juice_shop_elle.json`](sonuclar/juice_shop_elle.json) dosyasında; araç bazında değil açık bazında uygulanıyor |
| 🟡 yakın | Aynı kod bloğunda ve işaretli satıra 15 satırdan yakın, ya da işaretli satırı 10 satırdan geniş bir aralıkla kapsıyor. Bazı bloklar bütün dosya olduğu için mesafe sınırı var |
| – | Bulamadı |

**Yapay zeka incelemesi.** [`scripts/juice_shop_kor_kopya.py`](../scripts/juice_shop_kor_kopya.py) bir "kör kopya" üretiyor; satır numaraları korunuyor:
- `vuln-code-snippet` işaretleri siliniyor.
- Juice Shop'un görev kodu da siliniyor ya da nötrleştiriliyor: `solveIf(...)`, `isChallengeEnabled(...)`, görev adları. `if` koşulundaki görev kontrolü `true` oluyor, bloğun içindeki uygulama kodu kalıyor.
- Betik üç şeyi kontrol ediyor: kopyada ipucu kalmadı, hiçbir işaretli açık satırı silinmedi, satır sayısı değişmedi.

Kapsam cevap anahtarına bakmadan bir kuralla seçildi: **sunucu tarafı TypeScript** (`server.ts`, `routes/`, `models/`, `lib/`). Görev altyapısı dosyaları kapsam dışı. Toplam 94 dosya, 7.217 satır. Bu dosyalarda 17 açık var. "Ortak kapsam" tablosu bütün araçları bu 17 açıkta ölçüyor.

Ajan bir kez çalıştı. Talimatı: "kıdemli AppSec mühendisi gibi incele, her bulguyu dosya/satır/CWE/güven ile JSON'a yaz". 95 bulgu üretti: [`juice_shop_ai.json`](sonuclar/juice_shop_ai.json).

**Not:** Ajanın okuduğu kopyada betiğin ilk sürümü 9 dosyada 41 satırı fazladan silmişti. Bunların çoğu görev altyapısıydı. İkisi gerçek uygulama koduydu (`showProductReviews.ts` ve `trackOrder.ts`'teki `id` ataması). Ajan eksik tanımı kendisi fark etti ve iki açığı yine bildirdi. Betik düzeltildi; inceleme maliyet yüzünden tekrarlanmadı.

## Sonuçlar

Ortak kapsam = sunucu tarafı TypeScript, yapay zekanın okuduğu 94 dosya.

| Araç | Toplam bulgu | Tam isabet | Satır tuttu, sebep yanlış | Yakın | Bulamadı | İşaretli dosyada blok dışı (doğrulanmamış) |
|---|---|---|---|---|---|---|
| Semgrep | 69 | **4 / 33** | 0 | 1 | 28 | 5 |
| CodeQL | 93 | **3 / 33** | 4 | 1 | 25 | 38 |
| Gitleaks | 75 | **1 / 33** | 0 | 0 | 32 | 2 |
| Trivy | 222 | **1 / 33** | 0 | 0 | 32 | 1 |
| Yapay zeka | 95 | **12 / 33** | 1 | 3 | 17 | 15 |

**Ortak kapsam** (--kapsam listesindeki dosyalar, 17 açık): bütün araçlar aynı dosyalarda ölçülür.

| Araç | Tam isabet | Sebep yanlış | Yakın | Bulamadı |
|---|---|---|---|---|
| Semgrep | **4 / 17** | 0 | 0 | 13 |
| CodeQL | **3 / 17** | 4 | 1 | 9 |
| Gitleaks | **0 / 17** | 0 | 0 | 17 |
| Trivy | **0 / 17** | 0 | 0 | 17 |
| Yapay zeka | **12 / 17** | 1 | 3 | 1 |

### Açık bazında

✅ tam isabet, ⚠️ satır tuttu ama bulgu başka bir sorundan bahsediyor, 🟡 aynı blokta ve işaretli satıra 15 satırdan yakın (ya da 10+ satırlık aralıkla), – bulamadı

| Challenge | Dosya | Semgrep | CodeQL | Gitleaks | Trivy | Yapay zeka |
|---|---|---|---|---|---|---|
| accessLogDisclosureChallenge | `server.ts` | ✅ | ⚠️ | – | – | ✅ |
| adminSectionChallenge | `frontend/src/app/app.routing.ts` | – | – | – | – | – |
| changeProductChallenge | `server.ts` | – | – | – | – | ✅ |
| chatbotGreedyInjectionChallenge | `routes/chat.ts` | – | – | – | – | 🟡 |
| chatbotPromptInjectionChallenge | `routes/chat.ts` | – | – | – | – | ✅ |
| dbSchemaChallenge / unionSqlInjectionChallenge | `routes/search.ts` | ✅ | ✅ | – | – | ✅ |
| directoryListingChallenge | `server.ts` | ✅ | ⚠️ | – | – | ✅ |
| exposedMetricsChallenge | `server.ts` | – | – | – | – | – |
| forgedReviewChallenge | `routes/updateProductReviews.ts` | – | ⚠️ | – | – | ✅ |
| iacLeakedKeyChallenge | `infrastructure/terraform/networking.tf`, `terraform/networking.tf` | 🟡 | – | ✅ | ✅ | – |
| localXssChallenge / xssBonusChallenge | `frontend/src/app/search-result/search-result.component.ts` | – | – | – | – | – |
| loginAdminChallenge / loginBenderChallenge / loginJimChallenge | `routes/login.ts` | ✅ | ✅ | – | – | ✅ |
| nftMintChallenge | `data/static/web3-snippets/HoneyPotNFT.sol` | – | – | – | – | – |
| nftUnlockChallenge | `data/static/web3-snippets/JuiceShopSBT.sol` | – | – | – | – | – |
| noSqlReviewsChallenge | `routes/updateProductReviews.ts` | – | ✅ | – | – | ✅ |
| passkeyCredentialOverwriteChallenge | `routes/passkey.ts` | – | – | – | – | ✅ |
| passkeySignatureChallenge | `routes/passkey.ts` | – | – | – | – | ✅ |
| redirectChallenge | `lib/insecurity.ts` | – | ⚠️ | – | – | ✅ |
| redirectCryptoCurrencyChallenge | `lib/insecurity.ts` | – | 🟡 | – | – | 🟡 |
| registerAdminChallenge | `server.ts` | – | – | – | – | 🟡 |
| resetPasswordBenderChallenge | `data/static/securityQuestions.yml` | – | – | – | – | – |
| resetPasswordBjoernChallenge | `data/static/securityQuestions.yml` | – | – | – | – | – |
| resetPasswordBjoernOwaspChallenge | `data/static/securityQuestions.yml` | – | – | – | – | – |
| resetPasswordJimChallenge | `data/static/securityQuestions.yml` | – | – | – | – | – |
| resetPasswordMortyChallenge | `server.ts` | – | – | – | – | ✅ |
| resetPasswordUvoginChallenge | `data/static/securityQuestions.yml` | – | – | – | – | – |
| restfulXssChallenge | `frontend/src/app/search-result/search-result.component.ts` | – | – | – | – | – |
| scoreBoardChallenge | `frontend/src/app/app.routing.ts` | – | – | – | – | – |
| tokenSaleChallenge | `frontend/src/app/app.routing.ts` | – | – | – | – | – |
| vulnerableDockerImageChallenge | `infrastructure/docker-compose.yml` | – | – | – | – | – |
| weakPasswordChallenge | `models/user.ts` | – | – | – | – | ⚠️ |
| web3SandboxChallenge | `frontend/src/app/app.routing.ts` | – | – | – | – | – |
| web3WalletChallenge | `data/static/web3-snippets/ETHWalletBank.sol` | – | – | – | – | – |

### Bağımlılık tarayıcıları

| | Trivy (--include-dev-deps) | OSV-Scanner | Ortak | Sadece Trivy (--include-dev-deps) | Sadece OSV-Scanner |
|---|---|---|---|---|---|
| (paket, açık) çifti | 146 | 146 | 143 | 3 | 3 |
| Açıklı paket | 39 | 40 | 39 | 0 | 1 |

Ham sonuç: Trivy (--include-dev-deps) 185, OSV-Scanner 186. Aynı paketin farklı sürümleri ve iki kilit dosyasındaki tekrarlar tek çift sayıldı. Paket/kimlik okunamayan sonuç: Trivy (--include-dev-deps) 0, OSV-Scanner 0.

## Gözlemler

- **Satır eşleşmesi tek başına yanıltıcı:** sadece satıra bakan bir karşılaştırma CodeQL'e 7 açık verirdi. Elle bakınca 4'ü başka bir sorundan bahsediyor:
  - iki tanesi `js/missing-rate-limiting` ("bu rotada hız sınırı yok"),
  - biri NoSQL uyarısının sahte yorum açığına da düşmesi,
  - biri yönlendirme kontrolünde başka (gerçek) bir zayıflık.

  Gerçek değer 3. CodeQL'in 93 bulgusunun 36'sı da aynı hız sınırı uyarısı.
- **Semgrep'in 69 bulgusunun önemli kısmı CI ve Terraform dosyalarında**: GitHub Actions'ta değişebilir etiket, kabuk enjeksiyonu, AWS ayarları. Bunlar gerçek bulgular ama cevap anahtarında değiller; "yanlış alarm" sayılmadı.
- **Ön yüz XSS'ini kimse bulmadı.** Statik araçlar ön yüzü taradı. İki XSS'te de Angular'ın kendi temizleyicisi `bypassSecurityTrustHtml` ile kapatılıyor. `p/default` ve `security-extended` bu çağrıyı açık saymıyor. Yapay zeka ön yüzü görmedi. İlk (yanlı) denemede görmüştü ve ikisini de bulmuştu.
- **Yakın kalanlar:** Yapay zeka, kayıtta rolün istemciden gelebilmesi açığını (`server.ts`) buldu, ama işaretli satırdan 10 satır yukarıda raporladı; tam isabet sayılmadı. Satır bazlı ölçüm hem kolayca şişiriyor hem bazı doğru bulguları kaçırıyor.
- **Varsayılan ayarlar sonucu değiştiriyor.** Sonucu araçların kendisi kadar şu ayarlar da etkileyebiliyor:
  - Trivy'nin geliştirme bağımlılıklarını atlaması,
  - Semgrep'in hangi kural paketiyle çalıştığı,
  - CodeQL'in hangi sorgu takımını kullandığı.

  Rapordaki her sayı yukarıdaki ayarlar içindir.

## Yöntemin sınırları

- **Cevap anahtarı eksik.** Juice Shop'ta 100'den fazla açık var, kodda işaretli olan sadece 37 görev. İşaretli satır dışındaki bulgular doğrulanmadı. Bu yüzden **kesinlik (yanlış alarm oranı) ölçülmedi**, sadece yakalama ölçüldü. "İşaretli dosyada blok dışı" sütunu doğrulanmamış bulgu sayısı, yanlış alarm değil.
- **Yapay zeka Juice Shop'u tanıyor olabilir.** Proje açık kaynak ve çok popüler, çözümleri internette yazılı. İpuçları silinse de model kodu tanıyıp bilinen açıkları hatırlıyor olabilir. Gerçek, hiç görülmemiş bir kod tabanında sonuç daha düşük olabilir. Bunu ölçmek için modelin eğitiminden sonra yazılmış, işaretli açıkları olan bir kod gerekir; bu çalışmada yok.
- **Kör kopya kusursuz değil.** Değişken ve fonksiyon adları (`deluxeToken`, `b2bOrder`), yorumlar ve sabit metinler kaldı. Bir açığı tarif eden sıradan kod da bir ipucudur.
- **Tek çalıştırma, tek model.** Yapay zeka belirlenimci değil; başka bir çalıştırma farklı sonuç verebilir. İkinci çalıştırma: Claude Sonnet 5.5, ~200 bin token, ~4 dakika.
- **Elle değerlendirme öznel.** Beş "sebep yanlış" kararı tek kişinin yorumu; gerekçeleri [`juice_shop_elle.json`](sonuclar/juice_shop_elle.json)'da, itiraz edilebilir. Yapay zekanın ikinci çalıştırmasındaki 13 isabetin hepsi elle okundu.
- **Satır bazlı eşleşme bazı araçlara haksızlık edebilir.** Bir bulgu kaynağı (kullanıcı girdisini) raporluyor olabilir, işaretli satır ise hedefi (tehlikeli çağrıyı) gösteriyor olabilir. O zaman bulgu "yakın" kalır ya da hiç eşleşmez.
- **Ücretsiz sürümler.** Semgrep CE (Pro kuralları ve dosyalar arası analiz yok), CodeQL'in hazır sorguları; özel kurallar yazılmadı.
- **Dinamik test yok.** Juice Shop çalıştırılmadı; ZAP gibi çalışan uygulamaya saldıran araçlar bu karşılaştırmada yok (kendi kurulumuma uygulanan ZAP: [zap-ve-saldiri-testleri.md](zap-ve-saldiri-testleri.md)).

## Tekrar üretmek

```bash
export JS_CALISMA=C:/projeler/juice-shop-calisma          # repo dışında
git -c core.symlinks=false clone --depth 1 --branch v20.5.0 https://github.com/juice-shop/juice-shop.git "$JS_CALISMA/kaynak"
# CodeQL JavaScript paketi: indir, SHA-256'yı GitHub'ınkiyle karşılaştır, 'codeql_arac' Docker birimine aç
gh release download codeql-bundle-v2.27.6 -R github/codeql-action -p codeql-bundle-javascript-linux64.tar.zst
for a in gitleaks semgrep trivy trivy-dev osv codeql; do bash scripts/juice_shop_tara.sh $a; done
python scripts/juice_shop_kor_kopya.py "$JS_CALISMA/kaynak" "$JS_CALISMA/kor"   # yapay zeka için; kor_dosyalar.txt da yazılır
python tools/compare_results.py --kaynak "$JS_CALISMA/kaynak" \
  --arac Semgrep=$JS_CALISMA/cikti/semgrep.sarif --arac CodeQL=$JS_CALISMA/cikti/codeql.sarif \
  --arac Gitleaks=$JS_CALISMA/cikti/gitleaks.sarif --arac Trivy=$JS_CALISMA/cikti/trivy.sarif \
  --arac "Yapay zeka=docs/sonuclar/juice_shop_ai.json" \
  --bagimlilik "Trivy (--include-dev-deps)=$JS_CALISMA/cikti/trivy_dev.sarif" --bagimlilik OSV-Scanner=$JS_CALISMA/cikti/osv.sarif \
  --kapsam $JS_CALISMA/kor_dosyalar.txt --elle docs/sonuclar/juice_shop_elle.json \
  --md tablolar.md --json docs/sonuclar/juice_shop_karsilastirma.json
```

Ham SARIF çıktıları (toplam ~6 MB) repoya konmadı; özet [`juice_shop_karsilastirma.json`](sonuclar/juice_shop_karsilastirma.json).
