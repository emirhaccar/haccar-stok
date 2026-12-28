import os
import tempfile
import base64
import json
import streamlit as st
import streamlit.components.v1 as components

_BILESEN_DIZINI = os.path.join(tempfile.gettempdir(), "haccar_foto_comp_v3")
os.makedirs(_BILESEN_DIZINI, exist_ok=True)

_INDEX_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
  body { margin: 0; padding: 2px; background: transparent; }
  .box {
    border: 2px dashed #94a3b8;
    border-radius: 12px;
    padding: 14px 12px;
    text-align: center;
    background: #f8fafc;
    transition: all 0.15s;
  }
  .btn-row {
    display: flex;
    gap: 8px;
    justify-content: center;
    flex-wrap: wrap;
  }
  .btn-cam {
    flex: 1 1 140px;
    display: inline-block;
    background: #1d4ed8;
    color: #fff;
    padding: 11px 14px;
    border-radius: 8px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
  }
  .btn-gal {
    flex: 1 1 140px;
    display: inline-block;
    background: #1e293b;
    color: #fff;
    padding: 11px 14px;
    border-radius: 8px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    text-align: center;
  }
  .status { margin-top: 8px; font-size: 12px; color: #475569; }
</style>
</head>
<body>
  <div class="box">
    <div class="btn-row">
      <label class="btn-cam" for="camIn">📸 Kamerayla Çek</label>
      <label class="btn-gal" for="galIn" id="btnLbl">🖼️ Galeriden / Dosyadan Seç</label>
    </div>
    <div class="status" id="stTxt">Fotoğraf telefonda otomatik küçültülüp sunucuya aktarılır</div>
  </div>

  <!-- Doğrudan arka kamerayı açan input -->
  <input type="file" id="camIn" accept="image/*" capture="environment" style="display:none" />
  <!-- Hem galeri hem kamera/dosya menüsü sunan standart input -->
  <input type="file" id="galIn" accept="image/*" style="display:none" />

  <script>
    const camIn = document.getElementById("camIn");
    const galIn = document.getElementById("galIn");
    const stTxt = document.getElementById("stTxt");
    const btnLbl = document.getElementById("btnLbl");
    let maxDim = 1600;
    let initQuality = 0.82;
    let maxBase64Len = 260000;

    function sendMsg(type, data) {
      window.parent.postMessage(Object.assign({ isStreamlitMessage: true, type: type }, data), "*");
    }

    window.addEventListener("message", function(event) {
      if (event.data && event.data.type === "streamlit:render") {
        const args = event.data.args || {};
        if (args.etiket) btnLbl.innerText = args.etiket;
        if (args.max_dim) maxDim = args.max_dim;
        if (args.quality) initQuality = args.quality;
        if (args.max_b64_len) maxBase64Len = args.max_b64_len;
        sendMsg("streamlit:setFrameHeight", { height: 102 });
      }
    });

    sendMsg("streamlit:componentReady", { apiVersion: 1 });
    sendMsg("streamlit:setFrameHeight", { height: 102 });

    function hamDosyaGonder(file, dataUrl) {
      const b64 = dataUrl.split(",")[1];
      const kb = Math.round((b64.length * 3 / 4) / 1024);
      stTxt.innerText = "✅ Orijinal aktarıldı (" + kb + " KB)";
      sendMsg("streamlit:setComponentValue", {
        value: JSON.stringify({
          name: file.name || "foto.jpg",
          b64: b64,
          kb: kb,
          raw: true,
          ts: Date.now()
        })
      });
    }

    function dosyaIsle(e) {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      const mb = (file.size / 1024 / 1024).toFixed(1);
      stTxt.innerText = "⏳ Hazırlanıyor (" + mb + " MB)...";

      const reader = new FileReader();
      reader.onload = function(ev) {
        const rawDataUrl = ev.target.result;
        const img = new Image();

        img.onload = function() {
          try {
            let w = img.width;
            let h = img.height;
            if (!w || !h) {
              hamDosyaGonder(file, rawDataUrl);
              return;
            }
            if (w > maxDim || h > maxDim) {
              if (w > h) {
                h = Math.round((h * maxDim) / w);
                w = maxDim;
              } else {
                w = Math.round((w * maxDim) / h);
                h = maxDim;
              }
            }
            const canvas = document.createElement("canvas");
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#FFFFFF";
            ctx.fillRect(0, 0, w, h);
            ctx.drawImage(img, 0, 0, w, h);

            let q = initQuality;
            let dataUrl = canvas.toDataURL("image/jpeg", q);
            while (dataUrl.length > maxBase64Len && q > 0.35) {
              q -= 0.08;
              dataUrl = canvas.toDataURL("image/jpeg", q);
            }

            const b64 = dataUrl.split(",")[1];
            const kb = Math.round((b64.length * 3 / 4) / 1024);
            stTxt.innerText = "✅ Aktarıldı (" + kb + " KB)";

            sendMsg("streamlit:setComponentValue", {
              value: JSON.stringify({
                name: (file.name || "foto").replace(/\\.[^.]+$/, "") + ".jpg",
                b64: b64,
                kb: kb,
                raw: false,
                ts: Date.now()
              })
            });
          } catch (err) {
            hamDosyaGonder(file, rawDataUrl);
          }
        };

        img.onerror = function() {
          hamDosyaGonder(file, rawDataUrl);
        };

        img.src = rawDataUrl;
      };
      reader.readAsDataURL(file);
      e.target.value = "";
    }

    camIn.addEventListener("change", dosyaIsle);
    galIn.addEventListener("change", dosyaIsle);
  </script>
</body>
</html>
"""

with open(os.path.join(_BILESEN_DIZINI, "index.html"), "w", encoding="utf-8") as _f:
    _f.write(_INDEX_HTML)

_foto_component = components.declare_component("haccar_foto_yukleyici_v3", path=_BILESEN_DIZINI)


def _python_tarafi_normalize_et(ham_bytes, max_dim=1600, max_b64_len=260000):
    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(ham_bytes))
        if im.mode in ("RGBA", "P", "LA"):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1] if im.mode in ("RGBA", "LA") else None)
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((max_dim, max_dim))
        q = 82
        while q >= 35:
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=q, optimize=True)
            out = buf.getvalue()
            if len(base64.b64encode(out)) <= max_b64_len:
                return out
            q -= 8
        return out
    except Exception:
        return ham_bytes


def mobil_foto_al(etiket="🖼️ Galeriden / Dosyadan Seç", max_dim=1600, quality=0.82, max_b64_len=260000, key="foto_comp"):
    ham_sonuc = _foto_component(
        etiket=etiket,
        max_dim=max_dim,
        quality=quality,
        max_b64_len=max_b64_len,
        key=key,
        default=None,
    )
    if isinstance(ham_sonuc, str) and ham_sonuc.startswith("{"):
        try:
            veri = json.loads(ham_sonuc)
            if veri.get("b64"):
                ham_bytes = base64.b64decode(veri["b64"])
                if veri.get("raw"):
                    ham_bytes = _python_tarafi_normalize_et(ham_bytes, max_dim=max_dim, max_b64_len=max_b64_len)
                return {
                    "bytes": ham_bytes,
                    "name": veri.get("name", "foto.jpg"),
                    "kb": round(len(ham_bytes) / 1024),
                    "ts": veri.get("ts", 0),
                }
        except Exception:
            return None
    return None
