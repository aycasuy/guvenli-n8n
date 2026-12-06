# Güvenli n8n: Sertleştirilmiş Kurulum + Veteriner Randevu Demosu

n8n otomasyon platformunu, 2025–2026'da çıkan kritik açıklar (ör. **CVE-2026-21858 "Ni8mare"**, CVE-2025-68613)
göz önünde bulundurarak sertleştirilmiş şekilde kuran bir portfolyo projesi. Kurulumun üzerinde bir veteriner kliniği
randevu sistemi demosu çalışır.

> Durum: **Hafta 1: sertleştirilmiş kurulum** tamamlanıyor. Randevu akışları Hafta 2'de eklenecek.

## Mimari (şimdilik)

```
  Tarayıcı ──► 127.0.0.1:5678 ──► [ n8n 3.4.4 ] ──(internal ağ)──► [ Postgres 18.7 ]
              (sadece bu bilgisayar)   │                       dışa kapalı, port yok
                                       └──(egress ağ)──► dış API'ler (SMS vb., Hafta 2)
```

## Kurulum

Gereksinimler: Docker Desktop, Git, PowerShell (Windows).

```powershell
git clone https://github.com/aycasuy/<repo-adi>.git
cd <repo-adi>
powershell -ExecutionPolicy Bypass -File scripts\new-env.ps1   # güçlü rastgele sırlarla .env üretir
docker compose up -d
```

Ardından http://localhost:5678 adresini aç ve sahip (owner) hesabını güçlü bir şifreyle oluştur.

## Güvenlik

Ayrıntılar ve CVE → önlem eşleştirmesi için: **[SECURITY.md](SECURITY.md)**

Özet:
- Sabit imaj sürümleri, `latest` yok
- Panel yalnızca localhost'ta, Postgres dış ağdan izole
- n8n veritabanına superuser olmayan bir kullanıcıyla bağlanır
- Komut çalıştırma, disk, Git ve eski kod node'ları kapalı
- Code node'dan ortam değişkenlerine erişim kapalı
- Telemetri kapalı, Public API kapalı
- Sırlar `.env` dosyasında (git dışı), Gitleaks yerelde ve CI'da

## Lisans notu
n8n, [Sustainable Use License](https://github.com/n8n-io/n8n/blob/master/LICENSE.md) ile lisanslıdır. Bu repo yalnızca kişisel ve portfolyo amaçlıdır.
