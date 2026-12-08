/*
  Cámara + gestos de manos + foto/video para los visores 3Dmol.js (pdb.html y cod.html),
  con la misma apariencia y los mismos gestos que «Construye un átomo» (atomo.html) y «Con tus manos»:
    ✊ puño y mover la mano → girar · ☝️ señalar y mover → mover · ✌️ acercar/alejar la mano → zoom.
  Foto y video con captura.js (IllariCaptura). Sin servidores propios: MediaPipe desde jsdelivr.

  Uso:
    const ui = IllariVisorManos.iniciar({
      titulo: 'Hemoglobina', intro: '…', visor: elemento3Dmol, lienzo: () => canvasDe3Dmol,
      girar: (dx, dy) => …, mover: (dx, dy) => …, zoom: (factor) => …, centrar: () => …,
      nombreArchivo: () => 'illari-1abc', pieFoto: () => 'PDB 1ABC · RCSB PDB',
    });
    ui.estado('…'); ui.avisar('…'); ui.titulo('…');
*/
(function () {
  const MEDIAPIPE = 'https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.35';
  const MODELO_MANOS = 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task';
  const GESTO = { estirado: 1.15, doblado: 1.0, cuadros: 3, giro: 0.45, zoom: 1.5 };

  const CSS = `
  html, body { background: #0d1b24 !important; touch-action: none; user-select: none; }
  #vmVideo, #vmManos { position: fixed; inset: 0; width: 100%; height: 100%; }
  #vmVideo { z-index: 0; object-fit: cover; background: linear-gradient(160deg, #20414f, #0d1b24); }
  #vmVideo.espejo { transform: scaleX(-1); }
  #vmManos { z-index: 4; pointer-events: none; }
  #vmBarra { position: fixed; z-index: 5; left: 0; right: 0; top: 0; display: flex; align-items: center; gap: 8px;
    padding: calc(env(safe-area-inset-top) + 8px) 10px 8px; background: linear-gradient(rgba(0,0,0,.45), rgba(0,0,0,0)); }
  #vmLogo { height: 30px; }
  #vmTitulo { flex: 1; min-width: 0; color: #fff; font-weight: 800; font-size: 17px; text-shadow: 0 1px 3px rgba(0,0,0,.6);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .vmIcono { width: 42px; height: 42px; border: 0; border-radius: 21px; background: rgba(255,255,255,.88); color: #1B2F6E;
    display: flex; align-items: center; justify-content: center; font-size: 20px; font-weight: 800; box-shadow: 0 2px 4px rgba(0,0,0,.3); flex: none; }
  .vmIcono:active { opacity: .7; }
  .vmIcono svg { width: 22px; height: 22px; }
  #vmEstado { position: fixed; z-index: 5; left: 50%; transform: translateX(-50%); top: calc(env(safe-area-inset-top) + 62px);
    padding: 6px 12px; border-radius: 14px; background: rgba(0,0,0,.55); color: #fff; font-size: 13px; font-weight: 600; white-space: nowrap; }
  #vmEstado:empty { display: none; }
  #vmAviso { position: fixed; z-index: 6; left: 50%; top: calc(env(safe-area-inset-top) + 100px); transform: translate(-50%, 0) scale(.9); opacity: 0;
    max-width: 86%; padding: 10px 16px; border-radius: 14px; background: rgba(27,47,110,.94); color: #fff;
    font-size: 15px; font-weight: 700; text-align: center; transition: opacity .25s, transform .25s; pointer-events: none; }
  #vmAviso.ver { opacity: 1; transform: translate(-50%, 0) scale(1); }
  #vmCaptura { position: fixed; z-index: 5; right: 10px; top: 42%; transform: translateY(-50%); display: flex; flex-direction: column; gap: 14px; }
  #vmCaptura button { width: 52px; height: 52px; border-radius: 26px; border: 0; display: flex; align-items: center; justify-content: center; box-shadow: 0 2px 6px rgba(0,0,0,.35); }
  #vmCaptura button:active { transform: scale(.92); }
  #vmFoto { background: #fff; color: #1B2F6E; }
  #vmFoto svg { width: 26px; height: 26px; }
  #vmGrabar { background: rgba(255,255,255,.92); }
  #vmGrabar i { display: block; width: 22px; height: 22px; border-radius: 11px; background: #D32F2F; transition: all .2s; }
  #vmGrabar.grabando { background: #fff; }
  #vmGrabar.grabando i { width: 18px; height: 18px; border-radius: 4px; }
  #vmRec { position: fixed; z-index: 6; right: 72px; top: calc(42% + 33px); transform: translateY(-50%); display: none; white-space: nowrap;
    padding: 5px 12px; border-radius: 14px; background: rgba(211,47,47,.92); color: #fff; font-size: 14px; font-weight: 800; font-variant-numeric: tabular-nums; }
  #vmRec.ver { display: block; }
  #vmFlash { position: fixed; inset: 0; z-index: 30; background: #fff; opacity: 0; pointer-events: none; transition: opacity .25s; }
  #vmIntro { position: fixed; z-index: 10; inset: 0; display: flex; align-items: center; justify-content: center; padding: 20px; background: rgba(13,27,36,.72); }
  #vmIntro.oculto { display: none; }
  #vmIntro .tarjeta { width: 100%; max-width: 420px; padding: 18px; border-radius: 18px; background: #B8E3E9; box-shadow: 0 6px 20px rgba(0,0,0,.35); }
  #vmIntro h1 { margin: 0 0 4px; font-size: 20px; color: #1B2F6E; }
  #vmIntro h2 { margin: 0 0 16px; font-size: 15px; line-height: 1.7; color: #222; font-weight: 600; }
  #vmIntro .principal { width: 100%; height: 50px; border: 0; background: #1B2F6E; color: #fff; font-size: 16px; font-weight: 800; border-radius: 12px; box-shadow: 0 2px 4px rgba(0,0,0,.25); }
  #vmIntro .secundario { width: 100%; height: 42px; margin-top: 8px; border: 2px solid #1B2F6E; background: transparent; color: #1B2F6E; font-size: 14.5px; font-weight: 800; border-radius: 12px; }
  `;
  const SVG_CAMARA = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 7h-3l-2-3H9L7 7H4a1 1 0 0 0-1 1v11a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1V8a1 1 0 0 0-1-1z"/><path d="M9 13a3 3 0 0 1 5-2.2M15 13a3 3 0 0 1-5 2.2"/><path d="M14 9.5v1.5h-1.5M10 16.5V15h1.5"/></svg>';
  const SVG_CENTRAR = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/></svg>';
  const SVG_FOTO = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 7h-3l-2-3H9L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2z"/><circle cx="12" cy="13" r="3.5"/></svg>';

  function iniciar(op) {
    const params = new URLSearchParams(location.search);
    const SIN_CAMARA = params.get('camara') === '0';
    const st = document.createElement('style');
    st.textContent = CSS;
    document.head.appendChild(st);
    const html = `
      <video id="vmVideo" playsinline muted autoplay></video>
      <canvas id="vmManos"></canvas>
      <div id="vmBarra">
        <img id="vmLogo" src="logo_illari_ar.png" alt="Illari OpenLab" onerror="this.remove()" />
        <div id="vmTitulo"></div>
        <button class="vmIcono" id="vmCamara" aria-label="Cambiar cámara" title="Cambiar cámara">${SVG_CAMARA}</button>
        <button class="vmIcono" id="vmCentrar" aria-label="Centrar" title="Centrar">${SVG_CENTRAR}</button>
        <button class="vmIcono" id="vmAyuda" aria-label="Ayuda" title="Ayuda">?</button>
      </div>
      <div id="vmEstado"></div>
      <div id="vmCaptura">
        <button id="vmFoto" aria-label="Tomar foto" title="Tomar foto">${SVG_FOTO}</button>
        <button id="vmGrabar" aria-label="Grabar video" title="Grabar video"><i></i></button>
      </div>
      <div id="vmRec"></div>
      <div id="vmFlash"></div>
      <div id="vmAviso"></div>
      <div id="vmIntro"><div class="tarjeta"><h1 id="vmIntroTitulo"></h1><h2 id="vmIntroSub"></h2>
        <button class="principal" id="vmEmpezar">Empezar</button>
        <button class="secundario" id="vmSinCamara">Ver sin cámara</button></div></div>`;
    document.body.insertAdjacentHTML('afterbegin', html);
    const $ = (id) => document.getElementById(id);
    const video = $('vmVideo'), manos = $('vmManos');
    let W = innerWidth, H = innerHeight;
    const medir = () => {
      W = innerWidth; H = innerHeight;
      manos.width = W * devicePixelRatio; manos.height = H * devicePixelRatio;
    };
    medir();
    addEventListener('resize', medir);

    let tAviso = null;
    const estado = (t) => ($('vmEstado').textContent = t || '');
    const avisar = (t, ms = 1800) => {
      const a = $('vmAviso'); a.textContent = t; a.classList.add('ver');
      clearTimeout(tAviso); tAviso = setTimeout(() => a.classList.remove('ver'), ms);
    };
    const titulo = (t) => { $('vmTitulo').textContent = t; $('vmIntroTitulo').textContent = t; document.title = t + ' · Illari OpenLab'; };
    titulo(op.titulo || 'Visor 3D');

    const gestos = '✊ Puño y mueve la mano: gira.<br>☝️ Señala con el índice y mueve la mano: muévelo.<br>✌️ Acerca o aleja la mano: zoom.';
    const dedos = '☝️ Un dedo: gira.<br>✌️ Dos dedos: acerca o aleja (pellizca) y mueve.';
    $('vmIntroSub').innerHTML = `${gestos}<br>📷 A la derecha: foto o video.${op.intro ? '<br>' + op.intro : ''}`;
    if (SIN_CAMARA) {
      $('vmIntroSub').innerHTML = `${dedos}<br>📷 A la derecha: foto o video.${op.intro ? '<br>' + op.intro : ''}`;
      $('vmSinCamara').style.display = 'none';
      $('vmCamara').style.display = 'none';
    }

    // ---------------- cámara
    let modo = params.get('frontal') === '1' ? 'user' : 'environment', flujo = null;
    async function encender() {
      if (flujo) flujo.getTracks().forEach((t) => t.stop());
      try {
        flujo = await navigator.mediaDevices.getUserMedia({ video: { facingMode: modo, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
        video.srcObject = flujo;
        await video.play();
        video.classList.toggle('espejo', modo === 'user');
        return true;
      } catch (e) {
        console.warn(e);
        estado('Sin cámara: usa el dedo sobre la pantalla');
        return false;
      }
    }
    $('vmCamara').onclick = async () => {
      modo = modo === 'environment' ? 'user' : 'environment';
      previas = [];
      if (!flujo) { if (await encender()) cargarDetector(); return; }
      await encender();
    };
    $('vmCentrar').onclick = () => op.centrar && op.centrar();
    $('vmAyuda').onclick = () => { $('vmEmpezar').textContent = 'Continuar'; $('vmSinCamara').style.display = 'none'; $('vmIntro').classList.remove('oculto'); };
    document.addEventListener('visibilitychange', () => {
      if (document.hidden && flujo) { flujo.getTracks().forEach((t) => t.stop()); flujo = null; }
      else if (!document.hidden && iniciado && conCamara && !flujo) encender();
    });

    // ---------------- detector de manos
    let detector = null, ultimo = -1, previas = [], sigId = 0;
    async function cargarDetector() {
      if (detector) return;
      estado('Cargando el detector de manos…');
      try {
        const { FilesetResolver, HandLandmarker } = await import(`${MEDIAPIPE}/vision_bundle.mjs`);
        const archivos = await FilesetResolver.forVisionTasks(`${MEDIAPIPE}/wasm`);
        const opciones = (delegate) => ({
          baseOptions: { modelAssetPath: MODELO_MANOS, delegate }, runningMode: 'VIDEO', numHands: 2,
          minHandDetectionConfidence: 0.5, minHandPresenceConfidence: 0.5, minTrackingConfidence: 0.5,
        });
        try { detector = await HandLandmarker.createFromOptions(archivos, opciones('GPU')); }
        catch { detector = await HandLandmarker.createFromOptions(archivos, opciones('CPU')); }
        estado('');
      } catch (e) {
        console.warn(e);
        detector = null;
        estado('Detector de manos no disponible: usa el dedo');
        setTimeout(() => estado(''), 3000);
      }
    }
    function aPantalla(l) {
      const vw = video.videoWidth || W, vh = video.videoHeight || H;
      const esc = Math.max(W / vw, H / vh);
      let x = l.x * vw * esc + (W - vw * esc) / 2;
      const y = l.y * vh * esc + (H - vh * esc) / 2;
      if (modo === 'user') x = W - x;
      return { x, y };
    }
    function clasificar(P) {
      const d = (a, b) => Math.hypot(P[a].x - P[b].x, P[a].y - P[b].y);
      const razon = [[8, 6], [12, 10], [16, 14], [20, 18]].map(([p, a]) => d(p, 0) / (d(a, 0) || 1));
      const est = razon.map((x) => x > GESTO.estirado), dob = razon.map((x) => x < GESTO.doblado);
      if (dob.every(Boolean) && razon[0] < GESTO.doblado - 0.05) return 'puno';
      if (est[0] && est[1] && dob[2] && dob[3]) return 'paz';
      if (est[0] && dob[1] && dob[2] && dob[3]) return 'senalar';
      return null;
    }
    function procesar(listas) {
      const suave = (a, b, k) => ({ x: a.x * (1 - k) + b.x * k, y: a.y * (1 - k) + b.y * k });
      const usadas = new Set();
      const actuales = listas.map((lms) => {
        const P = lms.map(aPantalla);
        const m = { centro: P[9], tam: Math.hypot(P[0].x - P[9].x, P[0].y - P[9].y) || 1, candidato: clasificar(P) };
        let previa = null, dMin = Infinity;
        for (const p of previas) {
          if (usadas.has(p.id)) continue;
          const d = Math.hypot(p.centro.x - m.centro.x, p.centro.y - m.centro.y);
          if (d < dMin && d < 250) { dMin = d; previa = p; }
        }
        if (previa) usadas.add(previa.id);
        const cuenta = previa && previa.candidato === m.candidato ? previa.cuenta + 1 : 1;
        const gestoAntes = previa ? previa.gesto : null;
        return {
          id: previa ? previa.id : 'mano' + sigId++, centro: m.centro, candidato: m.candidato, cuenta,
          gesto: cuenta >= GESTO.cuadros ? m.candidato : gestoAntes, gestoAntes,
          centroSuave: previa ? suave(previa.centroSuave, m.centro, 0.5) : m.centro,
          centroSuaveAntes: previa ? previa.centroSuave : null,
          tamSuave: previa ? previa.tamSuave * 0.6 + m.tam * 0.4 : m.tam,
          tamAntes: previa ? previa.tamSuave : null,
        };
      });
      for (const m of actuales) {
        const a = m.centroSuaveAntes;
        if (!a || m.gestoAntes !== m.gesto) continue;
        const dx = m.centroSuave.x - a.x, dy = m.centroSuave.y - a.y;
        if (m.gesto === 'puno' && (dx || dy)) op.girar(dx * GESTO.giro, dy * GESTO.giro);
        else if (m.gesto === 'senalar' && (dx || dy)) op.mover(dx, dy);
        else if (m.gesto === 'paz' && m.tamAntes) {
          const f = (m.tamSuave / m.tamAntes) ** GESTO.zoom;
          if (Math.abs(f - 1) > 0.002) op.zoom(Math.min(1.15, Math.max(0.87, f)));
        }
      }
      previas = actuales;
      dibujar(actuales);
    }
    function icono(c, gesto, x, y) {
      c.save();
      c.strokeStyle = '#fff'; c.fillStyle = '#fff'; c.lineWidth = 2.5; c.lineCap = 'round'; c.lineJoin = 'round';
      const punta = (px, py, ang) => { c.beginPath(); c.moveTo(px + 6 * Math.cos(ang + 2.5), py + 6 * Math.sin(ang + 2.5)); c.lineTo(px, py); c.lineTo(px + 6 * Math.cos(ang - 2.5), py + 6 * Math.sin(ang - 2.5)); c.stroke(); };
      if (gesto === 'puno') { c.beginPath(); c.arc(x, y, 10, -Math.PI * 0.2, Math.PI * 1.4); c.stroke(); const a = Math.PI * 1.4; punta(x + 10 * Math.cos(a), y + 10 * Math.sin(a), a + Math.PI / 2); }
      else if (gesto === 'senalar') { c.beginPath(); c.moveTo(x - 12, y); c.lineTo(x + 12, y); c.moveTo(x, y - 12); c.lineTo(x, y + 12); c.stroke(); punta(x + 12, y, 0); punta(x - 12, y, Math.PI); punta(x, y - 12, -Math.PI / 2); punta(x, y + 12, Math.PI / 2); }
      else { c.font = '800 22px system-ui'; c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillText('±', x, y + 1); }
      c.restore();
    }
    function dibujar(lista) {
      const c = manos.getContext('2d'), k = devicePixelRatio;
      c.setTransform(k, 0, 0, k, 0, 0);
      c.clearRect(0, 0, W, H);
      for (const m of lista) {
        const p = m.centroSuave;
        c.lineWidth = 3;
        if (m.gesto) {
          c.strokeStyle = '#ffffff'; c.fillStyle = 'rgba(27,47,110,.55)';
          c.beginPath(); c.arc(p.x, p.y, 24, 0, 2 * Math.PI); c.fill(); c.stroke();
          icono(c, m.gesto, p.x, p.y);
        } else {
          c.strokeStyle = 'rgba(255,255,255,.6)';
          c.beginPath(); c.arc(p.x, p.y, 22, 0, 2 * Math.PI); c.stroke();
        }
      }
    }
    let simulando = null;
    function bucle(t) {
      if (simulando) procesar(simulando);
      else if (detector && flujo && video.readyState >= 2 && video.currentTime !== ultimo) {
        ultimo = video.currentTime;
        try { procesar(detector.detectForVideo(video, t).landmarks || []); } catch (e) { console.warn(e); }
      } else if (!flujo && previas.length) { previas = []; dibujar([]); }
      requestAnimationFrame(bucle);
    }
    requestAnimationFrame(bucle);

    // ---------------- foto y video (captura.js)
    function componer(g, w, h) {
      const fondo = g.createLinearGradient(0, 0, w * 0.4, h);
      fondo.addColorStop(0, '#20414f'); fondo.addColorStop(1, '#0d1b24');
      g.fillStyle = fondo; g.fillRect(0, 0, w, h);
      if (flujo && video.readyState >= 2 && window.IllariCaptura) IllariCaptura.dibujarVideoCubriendo(g, video, w, h, modo === 'user');
      if (op.antesDeCapturar) op.antesDeCapturar();
      const lz = op.lienzo && op.lienzo();
      if (lz) { const r = lz.getBoundingClientRect(); g.drawImage(lz, r.left, r.top, r.width, r.height); }
      const rb = $('vmBarra').getBoundingClientRect();
      const sombra = g.createLinearGradient(0, 0, 0, rb.bottom);
      sombra.addColorStop(0, 'rgba(0,0,0,.45)'); sombra.addColorStop(1, 'rgba(0,0,0,0)');
      g.fillStyle = sombra; g.fillRect(0, 0, w, rb.bottom);
      const logo = $('vmLogo');
      let x = 10;
      if (logo && logo.complete && logo.naturalWidth) { const rl = logo.getBoundingClientRect(); g.drawImage(logo, rl.left, rl.top, rl.width, rl.height); x = rl.right + 8; }
      const rt = $('vmTitulo').getBoundingClientRect();
      g.save();
      g.font = '800 17px system-ui, sans-serif'; g.textAlign = 'left'; g.textBaseline = 'middle';
      g.shadowColor = 'rgba(0,0,0,.6)'; g.shadowBlur = 3; g.shadowOffsetY = 1; g.fillStyle = '#fff';
      g.fillText($('vmTitulo').textContent, x, rt.top + rt.height / 2, w - x - 12);
      const pie = op.pieFoto ? op.pieFoto() : '';
      if (pie) {
        g.font = '800 13px system-ui, sans-serif';
        const ancho = Math.min(w - 20, g.measureText(pie).width + 20), y0 = h - 44;
        g.shadowBlur = 0; g.fillStyle = 'rgba(255,255,255,.88)';
        g.beginPath(); if (g.roundRect) g.roundRect(10, y0, ancho, 30, 12); else g.rect(10, y0, ancho, 30); g.fill();
        g.fillStyle = '#1B2F6E'; g.fillText(pie, 20, y0 + 15, ancho - 20);
      }
      g.restore();
    }
    const nombre = () => (op.nombreArchivo ? op.nombreArchivo() : 'illari-visor');
    $('vmFoto').onclick = async () => {
      if (!window.IllariCaptura) return avisar('No se pudo tomar la foto');
      $('vmFlash').style.opacity = 0.8; setTimeout(() => ($('vmFlash').style.opacity = 0), 150);
      try { await IllariCaptura.foto(componer, nombre()); avisar('Foto guardada en Descargas'); }
      catch (e) { console.warn(e); avisar('No se pudo tomar la foto'); }
    };
    if (window.IllariCaptura) {
      const grabadora = IllariCaptura.grabadora({
        componer, nombre, avisar: (t) => avisar(t, 2200),
        alCambiar: (est, s) => {
          const b = $('vmGrabar'), r = $('vmRec'), grabando = est === 'grabando';
          b.classList.toggle('grabando', grabando);
          b.setAttribute('aria-label', grabando ? 'Detener grabación' : 'Grabar video');
          r.classList.toggle('ver', grabando);
          const t = (n) => `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
          if (grabando) r.textContent = `● ${t(s)} / ${t(window.__illariMaxSegundos || IllariCaptura.MAX_SEGUNDOS)}`;
        },
      });
      $('vmGrabar').onclick = () => grabadora.alternar();
    } else $('vmGrabar').style.display = 'none';

    // ---------------- inicio
    let iniciado = false, conCamara = false;
    $('vmEmpezar').onclick = async () => {
      $('vmIntro').classList.add('oculto');
      if (iniciado) return;
      iniciado = true;
      if (SIN_CAMARA) { estado('Vista 3D: usa el dedo sobre la pantalla'); setTimeout(() => estado(''), 2500); return; }
      conCamara = true;
      if (await encender()) await cargarDetector();
    };
    $('vmSinCamara').onclick = () => {
      $('vmIntro').classList.add('oculto');
      iniciado = true;
      $('vmIntroSub').innerHTML = `${dedos}<br>📷 Arriba: enciende la cámara cuando quieras.`;
      estado('Vista 3D: usa el dedo sobre la pantalla'); setTimeout(() => estado(''), 2500);
    };

    window.__visorManos = { simularManos: (l) => { simulando = l; } };
    return { estado, avisar, titulo, barra: $('vmBarra') };
  }

  window.IllariVisorManos = { iniciar };
})();
