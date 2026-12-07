// Akış 3 (AI asistan): sohbet isteğinin girdisini doğrular. LLM'e gitmeden ÖNCE çalışır.
// Girdi: Webhook gövdesi { oturum, telefon, mesaj, kvkk_onay } (form sunucusu iletir).
// Çıktı: { gecerli: true, veri: {...} } ya da { gecerli: false, hata, mesaj }.
//
// - Telefon, sohbet kanalının kimliğidir (WhatsApp'ta numarayı kanal bildirir). Araçlar telefonu
//   buradan alır, yapay zekanın ürettiği metinden DEĞİL.
// - Acil durum anahtar kelimeleri burada, LLM'den bağımsız aranır: model hata yapsa ya da hiç
//   yanıt vermese bile "kliniği hemen ara" uyarısı gösterilir.

const ALANLAR = ['oturum', 'telefon', 'mesaj', 'kvkk_onay'];
const EN_FAZLA_MESAJ = 500;

const ACIL_IFADELER = [
  'nefes alam', 'nefes almakta', 'nefes alıp veremiyor', 'soluk alam',
  'bayıl', 'bilinci', 'bilincini', 'kendinde değil', 'tepki vermiyor',
  'nöbet', 'kasılı', 'kasılma', 'havale geçir',
  'kanaması durmuyor', 'durmayan kanama', 'çok kan kaybı', 'kan kusuyor', 'kanlı kusuyor',
  'zehir', 'çikolata yedi', 'üzüm yedi', 'ilaç yuttu', 'ilaç içti', 'antifriz',
  'araba çarptı', 'araç çarptı', 'yüksekten düştü', 'balkondan düştü',
  'doğuramıyor', 'doğum yapamıyor', 'yavru takıldı',
  'karnı şişti', 'karnı davul gibi', 'çiş yapamıyor', 'idrar yapamıyor',
  'yandı', 'yanık',
  'boğul', 'sıcak çarp', 'yuttu', 'felç', 'kanıyor', 'kanama', 'hareket etmiyor', 'kalkamıyor',
];

// Türkçe harfler sadeleştirilerek aranır: "nefes alamiyor" da "nefes alamıyor" kadar acildir.
function sade(metin) {
  return metin.toLocaleLowerCase('tr-TR').replace(/[çğıöşüâî]/g, (h) => 'cgiosuai'['çğıöşüâî'.indexOf(h)]);
}
const ACIL_SADE = ACIL_IFADELER.map(sade);

function hata(kod, mesaj) {
  return { json: { gecerli: false, hata: kod, mesaj } };
}

const govde = $input.item.json.body;
if (govde === null || typeof govde !== 'object' || Array.isArray(govde)) {
  return hata('GECERSIZ_GOVDE', 'İstek gövdesi bir JSON nesnesi olmalı.');
}
for (const anahtar of Object.keys(govde)) {
  if (!ALANLAR.includes(anahtar)) return hata('BILINMEYEN_ALAN', 'Beklenmeyen alan: ' + anahtar.slice(0, 40));
}
const { oturum, telefon, mesaj, kvkk_onay } = govde;
if (typeof oturum !== 'string' || !/^[A-Za-z0-9_-]{16,64}$/.test(oturum)) {
  return hata('GECERSIZ_OTURUM', 'Oturum kimliği geçersiz.');
}
if (typeof telefon !== 'string' || !/^\+905[0-9]{9}$/.test(telefon)) {
  return hata('GECERSIZ_TELEFON', 'Telefon +905XXXXXXXXX biçiminde olmalı.');
}
if (kvkk_onay !== true) {
  return hata('KVKK_ONAYI_YOK', 'KVKK onayı verilmeden sohbet başlatılamaz.');
}
if (typeof mesaj !== 'string') return hata('GECERSIZ_MESAJ', 'Mesaj metin olmalı.');
// Kontrol karakterleri (satır sonu hariç) atılır, boşluklar sadeleşir.
const temiz = mesaj.replace(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, ' ')
  .replace(/[ \t]+/g, ' ').trim();
if (temiz.length === 0) return hata('BOS_MESAJ', 'Mesaj boş olamaz.');
if (temiz.length > EN_FAZLA_MESAJ) {
  return hata('MESAJ_COK_UZUN', 'Mesaj en fazla ' + EN_FAZLA_MESAJ + ' karakter olabilir.');
}

const sadeMesaj = sade(temiz);
const acil = ACIL_SADE.some((ifade) => sadeMesaj.includes(ifade));

return {
  json: {
    gecerli: true,
    veri: {
      oturum,
      telefon,
      kvkk_onay: true,
      mesaj: temiz,
      acil_anahtar: acil,
      // Sohbet belleğinin anahtarı: oturum + telefon. Başkasının oturum kimliğini tahmin eden
      // biri, telefonu da bilmeden o sohbetin geçmişini göremez.
      bellek: oturum + ':' + telefon,
    },
  },
};
