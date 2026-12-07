// Randevu formu. Asıl doğrulama sunucuda (Akış 1); burada sadece kolaylık var.
// Kullanıcıya gösterilen her metin textContent ile yazılır, asla HTML olarak değil (XSS olmaz).
"use strict";

(function () {
  const form = document.getElementById("randevu-formu");
  const sonuc = document.getElementById("sonuc");
  const buton = document.getElementById("gonder");
  const saat = document.getElementById("saat");
  const tarih = document.getElementById("tarih");

  // Önce boş "Seçin", sonra 30 dakikalık slotlar: 09:00 ... 17:30
  const bos = document.createElement("option");
  bos.value = "";
  bos.textContent = "Seçin";
  saat.appendChild(bos);
  for (let dk = 9 * 60; dk <= 17 * 60 + 30; dk += 30) {
    const s = String(Math.floor(dk / 60)).padStart(2, "0") + ":" + String(dk % 60).padStart(2, "0");
    const secenek = document.createElement("option");
    secenek.value = s;
    secenek.textContent = s;
    saat.appendChild(secenek);
  }

  // Klinik İstanbul saatiyle çalışır; tarayıcının saat dilimi farklı olabilir. Bugünü ve şu anki
  // saati İstanbul'a göre alıyoruz ("en-CA" biçimi: 2026-12-07, "23:59").
  const istanbul = (secenekler) =>
    new Intl.DateTimeFormat("en-CA", Object.assign({ timeZone: "Europe/Istanbul" }, secenekler)).format(new Date());
  const istanbulBugun = () => istanbul({ year: "numeric", month: "2-digit", day: "2-digit" });
  const istanbulSaat = () => istanbul({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

  // Tarih seçimi: bugünden 59 gün sonrasına kadar. Sunucu "şu andan en fazla 60x24 saat" der;
  // 59 gün, son günün her saatinin bu sınırın içinde kalmasını garanti eder.
  const bugun = istanbulBugun();
  tarih.min = bugun;
  tarih.max = new Date(Date.parse(bugun + "T00:00:00Z") + 59 * 86400000).toISOString().slice(0, 10);

  // Bugün seçiliyse geçmiş saatler seçilemez (sunucu zaten GECMIS_TARIH der; bu sadece kolaylık).
  function saatleriGuncelle() {
    const simdi = tarih.value === istanbulBugun() ? istanbulSaat() : "";
    for (const secenek of saat.options) {
      if (secenek.value === "") continue;
      secenek.disabled = simdi !== "" && secenek.value <= simdi;
      if (secenek.disabled && secenek.selected) saat.value = "";
    }
  }
  tarih.addEventListener("change", saatleriGuncelle);

  // "0532 123 45 67", "532...", "90532..." -> "+905321234567". Biçim yanlışsa olduğu gibi gider,
  // sunucu GECERSIZ_TELEFON der.
  function telefonDuzelt(deger) {
    const yalin = deger.replace(/[\s\-().]/g, "");
    if (/^05[0-9]{9}$/.test(yalin)) return "+9" + yalin;
    if (/^5[0-9]{9}$/.test(yalin)) return "+90" + yalin;
    if (/^905[0-9]{9}$/.test(yalin)) return "+" + yalin;
    return yalin;
  }

  function goster(tur, satirlar) {
    sonuc.hidden = false;
    sonuc.className = tur;
    sonuc.replaceChildren();
    for (const satir of satirlar) {
      const p = document.createElement("p");
      p.textContent = satir;
      sonuc.appendChild(p);
    }
    sonuc.scrollIntoView({ block: "nearest" });
  }

  form.addEventListener("submit", async (olay) => {
    olay.preventDefault();
    const deger = (ad) => form.elements[ad].value;
    if (!deger("tarih") || !deger("saat")) {
      goster("hata", ["Lütfen tarih ve saat seçin."]);
      return;
    }
    const veri = {
      sahip_adi: deger("sahip_adi"),
      telefon: telefonDuzelt(deger("telefon")),
      eposta: deger("eposta"),
      hayvan_adi: deger("hayvan_adi"),
      hayvan_turu: deger("hayvan_turu"),
      sebep: deger("sebep"),
      // Klinik İstanbul saatinde çalışır (Türkiye'de yaz saati yok: sabit +03:00).
      randevu_zamani: deger("tarih") + "T" + deger("saat") + ":00+03:00",
      kvkk_onay: form.elements.kvkk_onay.checked,
    };

    buton.disabled = true;
    goster("bilgi", ["Gönderiliyor..."]);
    try {
      const yanit = await fetch("/api/randevu", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(veri),
        credentials: "omit",
      });
      const govde = await yanit.json().catch(() => ({}));
      if (yanit.status === 201 && typeof govde.takip_kodu === "string") {
        form.reset(); // dikkat: bundan sonra form değerleri sıfırdır, "veri" kullanılır
        saatleriGuncelle();
        goster("basarili", [
          "Randevunuz alındı: " + veri.randevu_zamani.slice(0, 10).split("-").reverse().join(".") +
            " saat " + veri.randevu_zamani.slice(11, 16) + ".",
          "Randevu kodunuz: " + govde.takip_kodu + " (iptal veya erteleme için saklayın)",
          "Randevudan bir gün önce SMS ile hatırlatma göndereceğiz.",
        ]);
      } else {
        goster("hata", [typeof govde.mesaj === "string" ? govde.mesaj : "Randevu alınamadı, lütfen tekrar deneyin."]);
      }
    } catch (e) {
      goster("hata", ["Sunucuya ulaşılamadı, lütfen tekrar deneyin."]);
    } finally {
      buton.disabled = false;
    }
  });
})();
