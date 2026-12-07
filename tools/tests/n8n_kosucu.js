// n8n Code node kodunu (n8n/akis1_dogrulama.js) n8n olmadan çalıştırır.
// Girdi (stdin, JSON): [{ "json": {body, headers}, "simdi_ms": <sayı> }, ...]
// Çıktı (stdout, JSON): her vaka için Code node'unun döndürdüğü json.
// test_n8n_dogrulama.py kullanır; elle çalıştırmak gerekmez.
'use strict';
const fs = require('fs');

const kod = fs.readFileSync(process.argv[2], 'utf8');
// Code node, kodu bir fonksiyonun gövdesi olarak çalıştırır ($json o anki öğedir).
const calistir = new Function('$json', kod);
const vakalar = JSON.parse(fs.readFileSync(0, 'utf8'));
const gercekNow = Date.now;
const sonuclar = vakalar.map((v) => {
  Date.now = () => v.simdi_ms;
  try {
    return calistir(v.json).json;
  } catch (e) {
    return { beklenmeyen_hata: String(e && e.message) };
  } finally {
    Date.now = gercekNow;
  }
});
process.stdout.write(JSON.stringify(sonuclar));
