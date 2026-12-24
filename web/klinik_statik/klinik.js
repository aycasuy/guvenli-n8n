// Klinik ekranı. Yetki ve kurallar sunucuda (web/klinik_sunucu.py, db/005); burada sadece görünüm var.
// Müşterinin yazdığı her şey textContent ile gösterilir, asla HTML olarak değil (XSS olmaz).
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const TURLER = { kedi: "Kedi", kopek: "Köpek", kus: "Kuş", tavsan: "Tavşan", diger: "Diğer" };
  const ISLEM = { ekle: "randevu ekledi", iptal: "randevu iptal etti",
                  geldi: "\"geldi\" işaretledi", gelmedi: "\"gelmedi\" işaretledi", geri_al: "işareti kaldırdı" };
  const GUN_MS = 86400000;
  const SAATLER = [];
  for (let dk = 540; dk <= 1050; dk += 30) {
    SAATLER.push(String(Math.floor(dk / 60)).padStart(2, "0") + ":" + String(dk % 60).padStart(2, "0"));
  }

  // Tarihler "YYYY-MM-DD" metni olarak tutulur; "şimdi" İstanbul saatine göredir.
  const istanbul = (s) => new Intl.DateTimeFormat("en-CA", Object.assign({ timeZone: "Europe/Istanbul" }, s)).format(new Date());
  const bugun = () => istanbul({ year: "numeric", month: "2-digit", day: "2-digit" });
  const simdi = () => istanbul({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const ekleGun = (t, n) => new Date(Date.parse(t + "T00:00:00Z") + n * GUN_MS).toISOString().slice(0, 10);
  const yaz = (t, s) => new Intl.DateTimeFormat("tr-TR", Object.assign({ timeZone: "UTC" }, s)).format(new Date(t + "T00:00:00Z"));
  const pazartesi = (t) => ekleGun(t, -((new Date(t + "T00:00:00Z").getUTCDay() + 6) % 7));
  const acikGun = (t) => (new Date(t + "T00:00:00Z").getUTCDay() === 0 ? ekleGun(t, 1) : t); // pazar kapalı

  let secili = acikGun(bugun());
  let veri = { randevular: [], islemler: [] };
  let gorulen = null;          // yenilemede ilk kez görünen randevular vurgulanır
  let gorulenHafta = "";
  let yeniler = new Set();
  let iptalRef = null;
  let sira = 0;

  function el(ad, metin, sinif) {
    const e = document.createElement(ad);
    if (metin !== undefined) e.textContent = metin;
    if (sinif) e.className = sinif;
    return e;
  }
  function goster(kutu, mesaj) {
    kutu.hidden = !mesaj;
    kutu.textContent = mesaj || "";
  }

  async function cagir(yol, govde) {
    let y;
    try {
      y = await fetch(yol, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(govde) });
    } catch (e) {
      return { hata: "AG", mesaj: "Sunucuya ulaşılamadı." };
    }
    const v = await y.json().catch(() => ({ hata: "SUNUCU", mesaj: "Beklenmeyen yanıt." }));
    if (v.hata === "OTURUM_YOK") girisGoster(gorulen === null ? "" : v.mesaj);
    return v;
  }

  function girisGoster(mesaj) {
    // Ekrandaki müşteri bilgisi oturumla birlikte silinir.
    veri = { randevular: [], islemler: [] };
    gorulen = null;
    for (const id of ["saatler", "islemler", "hafta"]) $(id).replaceChildren();
    for (const id of ["iptal-bilgi", "kim", "gun-ozet"]) $(id).textContent = "";
    $("ekle-formu").reset();
    for (const d of [$("ekle"), $("iptal")]) if (d.open) d.close();
    $("ekran").hidden = true;
    $("giris").hidden = false;
    goster($("giris-hata"), mesaj);
    $("kullanici").focus();
  }

  async function yukle(otomatik) {
    const bas = pazartesi(secili);
    const no = ++sira;
    const v = await cagir("/api/islem", { islem: "liste", bas: bas, otomatik: Boolean(otomatik) });
    if (no !== sira || v.hata === "OTURUM_YOK") return; // daha yeni bir istek var ya da çıkıldı
    if (v.hata) {
      if (gorulen === null) { $("giris").hidden = true; $("ekran").hidden = false; }
      goster($("uyari"), v.mesaj + " Gösterilen liste güncel olmayabilir.");
      return;
    }
    goster($("uyari"), "");
    const refler = new Set(v.randevular.map((r) => r.ref));
    if (gorulen !== null && gorulenHafta === bas) {
      for (const r of refler) if (!gorulen.has(r)) yeniler.add(r);
    } else {
      yeniler = new Set();
    }
    gorulen = refler;
    gorulenHafta = bas;
    veri = v;
    $("giris").hidden = true;
    $("ekran").hidden = false;
    $("kim").textContent = v.kullanici;
    $("yenilendi").textContent = "Güncellendi " + simdi();
    ciz();
  }

  function ciz() {
    const bas = pazartesi(secili);
    const hafta = $("hafta");
    const odak = hafta.contains(document.activeElement) ? document.activeElement.dataset.gun : null;
    hafta.replaceChildren();
    for (let i = 0; i < 6; i++) {
      const g = ekleGun(bas, i);
      const n = veri.randevular.filter((r) => r.tarih === g).length;
      const b = el("button", undefined, g === bugun() ? "bugun" : "");
      b.type = "button";
      b.dataset.gun = g;
      b.setAttribute("aria-pressed", String(g === secili));
      b.append(el("span", yaz(g, { weekday: "short" })), el("b", yaz(g, { day: "numeric", month: "short" })),
               el("span", n ? n + " randevu" : "boş", "soluk"));
      b.addEventListener("click", () => { secili = g; yeniler = new Set(); ciz(); });
      hafta.append(b);
      if (g === odak) b.focus();
    }

    const gunun = veri.randevular.filter((r) => r.tarih === secili);
    const say = (k) => gunun.filter((r) => r.katilim === k).length;
    $("gun-baslik").textContent = yaz(secili, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
    $("gun-ozet").textContent = gunun.length
      ? gunun.length + " randevu, " + say("geldi") + " geldi, " + say("gelmedi") + " gelmedi"
      : "Bu gün için randevu yok.";

    const liste = $("saatler");
    liste.replaceChildren();
    for (const s of SAATLER) {
      const r = gunun.find((x) => x.saat === s);
      liste.append(r ? randevuSatiri(r) : bosSatir(s));
    }

    const kayit = $("islemler");
    kayit.replaceChildren();
    for (const k of veri.islemler) {
      const li = el("li");
      li.append(el("b", k.kullanici), " " + (ISLEM[k.islem] || k.islem) + (k.kod ? " (" + k.kod + ")" : ""), el("br"),
                el("span", k.zaman, "soluk"));
      kayit.append(li);
    }
  }

  function dugme(metin, islev) {
    const b = el("button", metin);
    b.type = "button";
    b.addEventListener("click", () => islev(b));
    return b;
  }

  function bosSatir(s) {
    const li = el("li", undefined, "bos");
    li.append(el("time", s), el("span", "Boş"));
    const gecti = secili < bugun() || (secili === bugun() && s <= simdi());
    if (!gecti) {
      const d = el("div", undefined, "dugmeler");
      d.append(dugme("Ekle", () => ekleAc(secili, s)));
      li.append(d);
    }
    return li;
  }

  function randevuSatiri(r) {
    const li = el("li", undefined, yeniler.has(r.ref) ? "yeni" : "");
    const k = el("div", undefined, "kimlik");
    k.append(el("b", r.hayvan_adi), " (" + (TURLER[r.hayvan_turu] || r.hayvan_turu) + "), " + r.sahip_adi + " ");
    if (yeniler.has(r.ref)) k.append(el("span", "Yeni", "etiket"));
    if (r.katilim) k.append(el("span", r.katilim === "geldi" ? "Geldi" : "Gelmedi", "etiket " + r.katilim));
    k.append(el("br"), el("span", [r.telefon.replace(/^\+90(\d{3})(\d{3})(\d{2})(\d{2})$/, "0$1 $2 $3 $4"), r.kod, r.sebep]
      .filter(Boolean).join(" · "), "soluk"));
    const d = el("div", undefined, "dugmeler");
    if (r.katilim) {
      d.append(dugme("Geri al", (b) => isaretle(b, r.ref, "geri_al")));
    } else {
      if (r.gecti || (r.tarih === bugun() && dakika(r.saat) - dakika(simdi()) <= 60)) {
        d.append(dugme("Geldi", (b) => isaretle(b, r.ref, "geldi")));
      }
      if (r.gecti) d.append(dugme("Gelmedi", (b) => isaretle(b, r.ref, "gelmedi")));
      else d.append(dugme("İptal", () => iptalAc(r)));
    }
    li.append(el("time", r.saat), k, d);
    return li;
  }
  const dakika = (s) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3));

  async function isaretle(b, ref, deger) {
    b.disabled = true;
    const v = await cagir("/api/islem", { islem: "katilim", ref: ref, deger: deger });
    if (v.hata === "OTURUM_YOK") return;
    await yukle();
    if (v.hata) goster($("uyari"), v.mesaj);
  }

  function iptalAc(r) {
    iptalRef = r.ref;
    $("iptal-bilgi").textContent = yaz(r.tarih, { day: "numeric", month: "long" }) + " " + r.saat + ", " + r.hayvan_adi + " (" + r.sahip_adi + ")";
    $("iptal").showModal();
  }
  $("iptal-vazgec").addEventListener("click", () => $("iptal").close());
  $("iptal-onayla").addEventListener("click", async () => {
    $("iptal-onayla").disabled = true;
    const v = await cagir("/api/islem", { islem: "iptal", ref: iptalRef });
    $("iptal-onayla").disabled = false;
    if ($("iptal").open) $("iptal").close();
    if (v.hata === "OTURUM_YOK") return;
    await yukle();
    if (v.hata) goster($("uyari"), v.mesaj);
  });

  for (const s of SAATLER) $("e-saat").append(new Option(s, s));
  function ekleAc(tarih, saat) {
    $("ekle-formu").reset();
    goster($("ekle-hata"), "");
    $("e-tarih").min = bugun();
    $("e-tarih").max = ekleGun(bugun(), 59);
    $("e-tarih").value = tarih < bugun() ? acikGun(bugun()) : tarih;
    if (saat) $("e-saat").value = saat;
    $("ekle").showModal();
    $("e-sahip").focus();
  }
  $("ekle-ac").addEventListener("click", () => {
    const dolu = new Set(veri.randevular.filter((r) => r.tarih === secili).map((r) => r.saat));
    ekleAc(secili, SAATLER.find((s) => !dolu.has(s) && (secili > bugun() || s > simdi())));
  });
  $("ekle-vazgec").addEventListener("click", () => $("ekle").close());

  function telefonDuzelt(d) {
    const y = d.replace(/[\s\-().]/g, "");
    if (/^05[0-9]{9}$/.test(y)) return "+9" + y;
    if (/^5[0-9]{9}$/.test(y)) return "+90" + y;
    if (/^905[0-9]{9}$/.test(y)) return "+" + y;
    return y;
  }
  $("ekle-formu").addEventListener("submit", async (olay) => {
    olay.preventDefault();
    const f = olay.target.elements;
    const b = olay.target.querySelector("button[type=submit]");
    b.disabled = true;
    const tarih = f.tarih.value;
    const v = await cagir("/api/islem", {
      islem: "ekle", tarih: tarih, saat: f.saat.value, sahip_adi: f.sahip_adi.value, telefon: telefonDuzelt(f.telefon.value),
      hayvan_adi: f.hayvan_adi.value, hayvan_turu: f.hayvan_turu.value, sebep: f.sebep.value, kvkk_onay: f.kvkk_onay.checked,
    });
    b.disabled = false;
    if (v.hata) { if (v.hata !== "OTURUM_YOK") goster($("ekle-hata"), v.mesaj); return; }
    $("ekle").close();
    olay.target.reset();
    secili = tarih;
    await yukle();
  });

  $("giris-formu").addEventListener("submit", async (olay) => {
    olay.preventDefault();
    const f = olay.target.elements;
    const b = olay.target.querySelector("button");
    b.disabled = true;
    goster($("giris-hata"), "");
    const v = await cagir("/api/giris", { kullanici: f.kullanici.value.trim(), sifre: f.sifre.value });
    b.disabled = false;
    f.sifre.value = "";
    if (v.hata) { goster($("giris-hata"), v.mesaj); f.sifre.focus(); return; }
    secili = acikGun(bugun());
    await yukle();
  });
  $("cikis").addEventListener("click", async () => {
    await cagir("/api/cikis", {});
    girisGoster("");
  });

  const git = (gun) => { secili = gun; yukle(); };
  $("onceki").addEventListener("click", () => git(ekleGun(pazartesi(secili), -7)));
  $("sonraki").addEventListener("click", () => git(ekleGun(pazartesi(secili), 7)));
  $("bugun").addEventListener("click", () => git(acikGun(bugun())));

  // Formdan gelen randevular kendiliğinden görünsün. Sekme arkadayken istek atılmaz.
  setInterval(() => {
    if (!$("ekran").hidden && !document.hidden && !$("ekle").open && !$("iptal").open) yukle(true);
  }, 10000);

  yukle(); // açık oturum varsa ekran, yoksa giriş
})();
