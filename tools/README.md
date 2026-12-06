# tools/

Projenin Python yardımcı betikleri. Python 3.10+ gerekir.

| Betik | Hafta | Ne yapar |
|---|---|---|
| `fake_data.py` | 2 | Sahte ama gerçekçi randevu verisi üretir (geçerli, iptal ve hatalı girişler) ve webhook'a test isteği atar |
| `compare_results.py` | 4 | Güvenlik araçlarının çıktılarını (JSON/SARIF) okuyup Markdown karşılaştırma tablosu üretir |

Kurulum (betikler eklendikçe):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r tools\requirements.txt
pytest
```
