// Randevu asistanı sohbet sayfası. Asıl kontroller sunucuda (form sunucusu + Akış 3).
// Kullanıcıya ve asistana ait her metin textContent ile yazılır, asla HTML olarak değil (XSS olmaz):
// yapay zekanın yanıtı da güvenilmeyen metindir.
"use strict";

(function () {
  const baslat = document.getElementById("baslat");
  const sohbet = document.getElementById("sohbet");
  const mesajlar = document.getElementById("mesajlar");
  const yaz = document.getElementById("yaz");
  const kutu = document.getElementById("mesaj");
  const buton = document.getElementById("gonder");
  const durum = document.getElementById("durum");

  let oturum = null;
  let telefon = null;

  // "0532 123 45 67", "532...", "90532..." -> "+905321234567" (form.js ile aynı kural).
  function telefonDuzelt(deger) {
    const yalin = deger.replace(/[\s\-().]/g, "");
    if (/^05[0-9]{9}$/.test(yalin)) return "+9" + yalin;
    if (/^5[0-9]{9}$/.test(yalin)) return "+90" + yalin;
    if (/^905[0-9]{9}$/.test(yalin)) return "+" + yalin;
    return yalin;
  }

  // Tahmin edilemez oturum kimliği (32 karakter). Sadece bu sayfanın belleğinde durur;
  // sayfa yenilenince yeni sohbet başlar.
  function yeniOturum() {
    const b = new Uint8Array(24);
    crypto.getRandomValues(b);
    return btoa(String.fromCharCode.apply(null, b)).replace(/\+/g, "-").replace(/\//g, "_");
  }

  function durumYaz(metin) {
    durum.hidden = !metin;
    durum.textContent = metin || "";
  }

  function ekle(kimden, metin, sinif) {
    const p = document.createElement("p");
    p.className = "balon " + kimden + (sinif ? " " + sinif : "");
    p.textContent = metin;
    mesajlar.appendChild(p);
    mesajlar.scrollTop = mesajlar.scrollHeight;
  }

  baslat.addEventListener("submit", (olay) => {
    olay.preventDefault();
    const t = telefonDuzelt(baslat.elements.telefon.value);
    if (!/^\+905[0-9]{9}$/.test(t)) {
      durumYaz("Telefon 05XX XXX XX XX biçiminde olmalı.");
      return;
    }
    if (!baslat.elements.kvkk_onay.checked) {
      durumYaz("Sohbet için KVKK onayı gerekli.");
      return;
    }
    telefon = t;
    oturum = yeniOturum();
    baslat.hidden = true;
    sohbet.hidden = false;
    durumYaz("");
    ekle("asistan", "Merhaba! Randevu almak, boş saatleri öğrenmek ya da randevunuzu iptal etmek/ertelemek için yazabilirsiniz.");
    kutu.focus();
  });

  yaz.addEventListener("submit", async (olay) => {
    olay.preventDefault();
    const metin = kutu.value.trim();
    if (!metin) return;
    ekle("kullanici", metin);
    kutu.value = "";
    buton.disabled = true;
    durumYaz("Asistan yazıyor...");
    try {
      const yanit = await fetch("/api/sohbet", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ oturum: oturum, telefon: telefon, mesaj: metin, kvkk_onay: true }),
        credentials: "omit",
      });
      const govde = await yanit.json().catch(() => ({}));
      if (yanit.status === 200 && typeof govde.yanit === "string") {
        ekle("asistan", govde.yanit, govde.aciliyet === "acil" ? "acil" : "");
      } else {
        ekle("asistan", typeof govde.mesaj === "string" ? govde.mesaj : "Şu an yanıt verilemiyor, lütfen tekrar deneyin.", "hata");
      }
    } catch (e) {
      ekle("asistan", "Sunucuya ulaşılamadı, lütfen tekrar deneyin.", "hata");
    } finally {
      buton.disabled = false;
      durumYaz("");
      kutu.focus();
    }
  });

  // Enter gönderir, Shift+Enter yeni satır.
  kutu.addEventListener("keydown", (olay) => {
    if (olay.key === "Enter" && !olay.shiftKey) {
      olay.preventDefault();
      yaz.requestSubmit();
    }
  });
})();
