// Akış 3 (AI asistan): agent çıktısını kullanıcıya gidecek yanıta ve kayıt satırlarına çevirir.
// - Model her yanıtın ilk satırına [ACIL] ya da [NORMAL] yazar (sistem talimatı). Etiket
//   kullanıcıya gösterilmez. Sadece açık [NORMAL] etiketi normal sayılır: etiket yoksa, bozuksa
//   ya da anahtar kelime acil diyorsa acil sayılır (güvenli taraf; yanlış alarm, kaçırılan
//   acilden iyidir).
// - Kayıt metni veritabanında maskelenip 1000 karaktere kısaltılır. Burada önce kısaltılsaydı
//   kesilen bir numara maskelenmeden kalabilirdi; bu yüzden burada sadece geniş bir üst sınır var.
// - Acil yanıtın başına SABİT uyarı eklenir (modelin metnine güvenilmez).
// - Kayıt satırları: asistan yanıtı + her araç çağrısı. Metinleri veritabanı maskeler (db/003).

const ACIL_UYARI = 'ACİL DURUM: Lütfen hemen kliniği arayın: 0212 000 00 00 (demo numara). ' +
  'Klinik kapalıysa en yakın 7/24 veteriner acil servisine gidin.';
const EN_FAZLA_YANIT = 1200;
const EN_FAZLA_KAYIT = 4000;
// Araç girdisinden kayda yazılmayan alanlar: serbest metin (sebep) tıbbi bilgi içerebilir.
const KAYITTA_YOK = ['sebep'];

const girdi = $('Girdiyi Dogrula').item.json.veri;
let metin = typeof $json.output === 'string' ? $json.output.trim() : '';

let etiket = null;
const eslesme = metin.match(/^\[(ACIL|NORMAL)\]\s*/i);
if (eslesme) {
  etiket = eslesme[1].toUpperCase();
  metin = metin.slice(eslesme[0].length).trim();
}
// Metnin içinde kalan etiketler de temizlenir.
metin = metin.replace(/\[(ACIL|NORMAL)\]/gi, '').trim();

const acil = girdi.acil_anahtar === true || etiket !== 'NORMAL';
if (!metin) metin = 'Mesajınızı anlayamadım, randevu için tarih ve saat yazabilir misiniz?';
if (metin.length > EN_FAZLA_YANIT) metin = metin.slice(0, EN_FAZLA_YANIT) + '…';
if (acil) metin = ACIL_UYARI + '\n\n' + metin;

const aciliyet = acil ? 'acil' : 'normal';
const kayitlar = [];
for (const adim of Array.isArray($json.intermediateSteps) ? $json.intermediateSteps : []) {
  const eylem = adim && adim.action ? adim.action : {};
  // Telefon/oturum zaten araç girdisinde yok (sohbetten gelir); sadece modelin verdiği alanlar yazılır.
  const girdiler = {};
  const ham = eylem.toolInput && typeof eylem.toolInput === 'object' ? eylem.toolInput : {};
  for (const [anahtar, deger] of Object.entries(ham)) {
    if (!KAYITTA_YOK.includes(anahtar)) girdiler[anahtar] = deger;
  }
  kayitlar.push({
    yon: 'arac',
    arac: String(eylem.tool || '-').slice(0, 40),
    metin: ('girdi=' + JSON.stringify(girdiler) + ' sonuc=' + String(adim.observation || '')).slice(0, EN_FAZLA_KAYIT),
    aciliyet: null,
  });
}
kayitlar.push({ yon: 'asistan', arac: null, metin, aciliyet });

return { json: { yanit: metin, aciliyet, kayitlar } };
