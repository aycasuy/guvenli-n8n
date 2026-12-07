// Akış 1: randevu doğrulama
// n8n Code node'u: Mode "Run Once for Each Item", Language "JavaScript".
// Bu dosyanın TAMAMI Code node'una yapıştırılır. Repodaki kopya asıl kaynaktır;
// n8n'de değiştirirsen buraya da geri kopyala.
//
// Kurallar: docs/randevu-api.md. Python karşılığı: tools/randevu_kurallari.py.
// tools/tests/test_n8n_dogrulama.py bu kodu Node.js'te çalıştırıp binlerce girdide
// Python kurallarıyla aynı sonucu verdiğini kontrol eder.
//
// Çıktı (her zaman tek öğe):
//   geçerli:  { gecerli: true,  veri: { ...temizlenmiş 8 alan } }
//   hatalı:   { gecerli: false, durum: 400, hata: "<KOD>", mesaj: "<açıklama>" }
// Mesajlar alan ADINI söyler ama gönderilen DEĞERİ asla geri yazmaz.

const ALANLAR = ['sahip_adi', 'telefon', 'eposta', 'hayvan_adi', 'hayvan_turu', 'sebep', 'randevu_zamani', 'kvkk_onay'];
const ZORUNLU = ['sahip_adi', 'telefon', 'hayvan_adi', 'hayvan_turu', 'randevu_zamani', 'kvkk_onay'];
const HAYVAN_TURLERI = ['kedi', 'kopek', 'kus', 'tavsan', 'diger'];
const UZUNLUK = { sahip_adi: [2, 60], eposta: [0, 254], hayvan_adi: [1, 40], sebep: [0, 200] };
const EN_FAZLA_GUN_ILERI = 60;
const EN_FAZLA_GOVDE_BAYT = 4096;
const ISTANBUL_SN = 3 * 3600; // Türkiye 2016'dan beri sabit UTC+3

// Python'un str.strip()'inin boşluk saydığı karakterler. JS'nin trim()'i farklı bir küme
// kullanır (ör. U+FEFF'i kırpar, U+001C ve U+0085'i kırpmaz); iki taraf aynı sonucu versin diye
// küme elle yazıldı.
const B = '\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000';
// Kırpılan karakterler: boşluklar + görünmez karakterler (sıfır genişlikli boşluk vb.).
// Tek kümede kırpılır: "\u200b \u200b" gibi sırayla dizilmiş karışık bir değer de tamamen boşalır.
const KIRPILAN =
  '\u0009\u000a\u000b\u000c\u000d\u001c\u001d\u001e\u001f\u0020\u0085\u00a0\u1680\u2000\u2001' +
  '\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000' +
  '\u200b\u200c\u200d\u2060\ufeff';

// Kontrol karakterleri, satır ayırıcılar, yön değiştirme (bidi), tek kalmış vekil kodlar.
// "u" bayrağı: emoji gibi geçerli vekil ÇİFTLERİ tek karakter sayılır ve reddedilmez.
const YASAK_KARAKTER = /[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]/u;
const TELEFON = /^\+905[0-9]{9}$/;
const EPOSTA = new RegExp('^[^@' + B + ']+@[^@' + B + ']+\\.[^@' + B + ']+$');
const ZAMAN = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(?:Z|([+-])([0-9]{2}):([0-9]{2}))$/;

const MESAJLAR = {
  GECERSIZ_GOVDE: 'İstek gövdesi geçerli bir JSON nesnesi değil veya 4 KB\'tan büyük.',
  BILINMEYEN_ALAN: 'Sözleşmede olmayan bir alan gönderildi',
  EKSIK_ALAN: 'Zorunlu alan eksik veya boş',
  GECERSIZ_TIP: 'Alanın türü yanlış',
  ALAN_COK_UZUN: 'Alan çok uzun',
  ALAN_COK_KISA: 'Alan çok kısa',
  GECERSIZ_KARAKTER: 'Alanda izin verilmeyen karakter var',
  GECERSIZ_TELEFON: 'Telefon +905XXXXXXXXX biçiminde olmalı',
  GECERSIZ_EPOSTA: 'E-posta adresi geçersiz',
  GECERSIZ_TUR: 'Hayvan türü şunlardan biri olmalı: kedi, kopek, kus, tavsan, diger',
  GECERSIZ_ZAMAN: 'Randevu zamanı geçersiz (ör. 2026-12-14T10:00:00+03:00)',
  GECMIS_TARIH: 'Randevu zamanı geçmişte',
  COK_ILERI_TARIH: 'Randevu en fazla 60 gün sonrası için alınabilir',
  MESAI_DISI: 'Klinik Pazartesi-Cumartesi 09:00-17:30 arası randevu veriyor',
  SLOT_DISI: 'Randevular saat başı veya buçukta başlar',
  KVKK_ONAY_YOK: 'KVKK onayı verilmeden randevu alınamaz',
};

class Hata extends Error {
  constructor(kod, alan) { super(kod); this.kod = kod; this.alan = alan; }
}

// Döngüyle kırpar (regex değil): "x" + 100.000 boşluk + "x" gibi bir girdide
// /[...]+$/ regex'i karesel zamanda çalışıp CPU'yu kilitler (ReDoS benzeri).
function kirp(s) {
  let bas = 0;
  let son = s.length;
  while (bas < son && KIRPILAN.includes(s[bas])) bas++;
  while (son > bas && KIRPILAN.includes(s[son - 1])) son--;
  return s.slice(bas, son);
}

// Python'daki len() gibi karakter (kod noktası) sayar; emoji 2 değil 1 sayılır.
const uzunluk = (s) => Array.from(s).length;

const al = (veri, alan) => (Object.prototype.hasOwnProperty.call(veri, alan) ? veri[alan] : null);
const bosMu = (d) => d === null || d === undefined || (typeof d === 'string' && kirp(d) === '');

function utf8Bayt(s) {
  let n = 0;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c < 0x80) n += 1;
    else if (c < 0x800) n += 2;
    else if (c >= 0xd800 && c <= 0xdbff && i + 1 < s.length &&
             s.charCodeAt(i + 1) >= 0xdc00 && s.charCodeAt(i + 1) <= 0xdfff) { n += 4; i++; }
    else n += 3;
  }
  return n;
}

function metinKontrol(veri, alan) {
  const d = al(veri, alan);
  if (d === null) return;
  if (typeof d !== 'string') throw new Hata('GECERSIZ_TIP', alan);
  if (YASAK_KARAKTER.test(d)) throw new Hata('GECERSIZ_KARAKTER', alan);
  if (UZUNLUK[alan]) {
    const [enAz, enCok] = UZUNLUK[alan];
    const n = uzunluk(kirp(d));
    if (n > enCok) throw new Hata('ALAN_COK_UZUN', alan);
    if (n < enAz) throw new Hata('ALAN_COK_KISA', alan);
  }
}

// Zamanı { sn: UTC saniye, us: mikrosaniye } olarak çözer. Sadece sözleşmedeki tek biçim.
function zamaniCoz(s) {
  const m = ZAMAN.exec(s);
  if (!m) throw new Hata('GECERSIZ_ZAMAN', 'randevu_zamani');
  const [yil, ay, gun, saat, dk, sn] = m.slice(1, 7).map(Number);
  const us = m[7] ? Number(m[7].padEnd(6, '0')) : 0;
  let ofsetDk = 0;
  if (m[8]) {
    ofsetDk = Number(m[9]) * 60 + Number(m[10]);
    if (ofsetDk >= 24 * 60) throw new Hata('GECERSIZ_ZAMAN', 'randevu_zamani');
    if (m[8] === '-') ofsetDk = -ofsetDk;
  }
  const artik = (yil % 4 === 0 && yil % 100 !== 0) || yil % 400 === 0;
  const aydakiGun = [31, artik ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][ay - 1];
  if (yil < 1 || ay < 1 || ay > 12 || gun < 1 || gun > aydakiGun || saat > 23 || dk > 59 || sn > 59) {
    throw new Hata('GECERSIZ_ZAMAN', 'randevu_zamani'); // ör. 30 Şubat, 25:00
  }
  const t = new Date(0);
  t.setUTCFullYear(yil, ay - 1, gun); // Date.UTC(50, ...) 1950 sanar; bu yöntem yılı aynen alır
  t.setUTCHours(saat, dk, sn, 0);
  return { sn: t.getTime() / 1000 - ofsetDk * 60, us };
}

const once = (a, b) => a.sn < b.sn || (a.sn === b.sn && a.us < b.us);

function dogrula(veri, simdi) {
  if (veri === null || typeof veri !== 'object' || Array.isArray(veri)) throw new Hata('GECERSIZ_GOVDE');

  for (const alan of Object.keys(veri)) {
    if (!ALANLAR.includes(alan)) throw new Hata('BILINMEYEN_ALAN', alan);
  }
  for (const alan of ZORUNLU) {
    if (bosMu(al(veri, alan))) throw new Hata('EKSIK_ALAN', alan);
  }

  metinKontrol(veri, 'sahip_adi');

  metinKontrol(veri, 'telefon');
  if (!TELEFON.test(veri.telefon)) throw new Hata('GECERSIZ_TELEFON', 'telefon');

  metinKontrol(veri, 'eposta');
  const eposta = al(veri, 'eposta');
  if (!bosMu(eposta) && !EPOSTA.test(kirp(eposta))) throw new Hata('GECERSIZ_EPOSTA', 'eposta');

  metinKontrol(veri, 'hayvan_adi');

  metinKontrol(veri, 'hayvan_turu');
  if (!HAYVAN_TURLERI.includes(veri.hayvan_turu)) throw new Hata('GECERSIZ_TUR', 'hayvan_turu');

  metinKontrol(veri, 'sebep');

  metinKontrol(veri, 'randevu_zamani');
  const z = zamaniCoz(veri.randevu_zamani);
  if (!once(simdi, z)) throw new Hata('GECMIS_TARIH', 'randevu_zamani');
  if (once({ sn: simdi.sn + EN_FAZLA_GUN_ILERI * 86400, us: simdi.us }, z)) {
    throw new Hata('COK_ILERI_TARIH', 'randevu_zamani');
  }
  const yerel = new Date((z.sn + ISTANBUL_SN) * 1000);
  const gunSn = yerel.getUTCHours() * 3600 + yerel.getUTCMinutes() * 60 + yerel.getUTCSeconds();
  // 09:00 <= saat <= 17:30 (17:30:00.000001 bile dışarıda), Pazar (0) kapalı
  if (yerel.getUTCDay() === 0 || gunSn < 9 * 3600 || gunSn > 17.5 * 3600 || (gunSn === 17.5 * 3600 && z.us > 0)) {
    throw new Hata('MESAI_DISI', 'randevu_zamani');
  }
  if ((yerel.getUTCMinutes() !== 0 && yerel.getUTCMinutes() !== 30) || yerel.getUTCSeconds() !== 0 || z.us !== 0) {
    throw new Hata('SLOT_DISI', 'randevu_zamani');
  }

  const kvkk = veri.kvkk_onay;
  if (typeof kvkk !== 'boolean') throw new Hata('GECERSIZ_TIP', 'kvkk_onay');
  if (kvkk !== true) throw new Hata('KVKK_ONAY_YOK', 'kvkk_onay');
  return yerel;
}

// Veritabanına yazılacak hali: metinler kırpılır, boş isteğe bağlı alan null olur,
// zaman İstanbul saatiyle tek biçimde yazılır.
function temizle(veri, yerel) {
  const temiz = {};
  for (const alan of ALANLAR) {
    let d = al(veri, alan);
    if (typeof d === 'string') {
      d = kirp(d);
      if (d === '' && !ZORUNLU.includes(alan)) d = null;
    }
    temiz[alan] = d;
  }
  const iki = (n) => String(n).padStart(2, '0');
  temiz.randevu_zamani = String(yerel.getUTCFullYear()).padStart(4, '0') + '-' + iki(yerel.getUTCMonth() + 1) +
    '-' + iki(yerel.getUTCDate()) + 'T' + iki(yerel.getUTCHours()) + ':' + iki(yerel.getUTCMinutes()) + ':00+03:00';
  return temiz;
}

// ---- n8n'in çalıştırdığı kısım ----
const govde = $json.body;
const ms = Date.now();
const simdi = { sn: Math.floor(ms / 1000), us: (ms % 1000) * 1000 };
try {
  // Boyut: 4 KB sınırı. Content-Length başlığına tek başına güvenilmez: n8n gzip'li gövdeyi
  // açar ama başlık sıkıştırılmış boyutu gösterir (154 baytlık istek 100 KB metne açılabilir).
  // Bu yüzden çözülmüş gövdenin boyutu da ölçülür; büyük olan kullanılır.
  const baslikBoyu = Number(($json.headers || {})['content-length']) || 0;
  let govdeBoyu;
  try {
    govdeBoyu = utf8Bayt(JSON.stringify(govde) || '');
  } catch (e) {
    throw new Hata('GECERSIZ_GOVDE'); // ör. aşırı iç içe gövde
  }
  if (Math.max(baslikBoyu, govdeBoyu) > EN_FAZLA_GOVDE_BAYT) throw new Hata('GECERSIZ_GOVDE');

  const yerel = dogrula(govde, simdi);
  return { json: { gecerli: true, veri: temizle(govde, yerel) } };
} catch (e) {
  if (!(e instanceof Hata)) throw e; // beklenmeyen hata: n8n 500 döner, ayrıntı dışarı çıkmaz
  // Bilinmeyen alanın adı istemciden gelir (uzun/zararlı metin olabilir): yanıta yazılmaz.
  const mesaj = MESAJLAR[e.kod] + (e.alan && e.kod !== 'BILINMEYEN_ALAN' ? ` (${e.alan})` : '');
  return { json: { gecerli: false, durum: 400, hata: e.kod, mesaj } };
}
