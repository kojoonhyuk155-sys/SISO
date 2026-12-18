/* SISO 지도 어댑터
 * - 페이지에 TMAP 앱키가 있으면 TMAP 벡터 지도(Tmapv3)로, 실패하면 TMAP v2(래스터)로,
 *   그것도 없거나 실패·지연(4초)이면 Leaflet(OpenStreetMap 타일, 옅게)로 그린다.
 * - 페이지 코드는 SisoMap.create(...) 하나만 쓴다. 두 엔진 모두 같은 함수(circle, pin, dot, polygon, areas, group, legend)를 준다.
 */
(function () {
  'use strict';
  // 키 없는 바탕 지도: OpenStreetMap 기본 타일을 CSS 필터로 옅게(voyager = 살짝 옅게, light = 회색조).
  // CARTO 타일은 2026-12 확인 시 API 키가 필요해져서(타일에 'API KEY REQUIRED') 쓰지 않는다.
  const TILES = {
    voyager: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    light: 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
    hot: 'https://{s}.tile.openstreetmap.fr/hot/{z}/{x}/{y}.png',
  };
  const ATTR = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> 기여자';
  const TIMEOUT_MS = 4000;

  // ── SVG 핀 ──────────────────────────────────────────
  const GLYPH = {
    store: '<path d="M8 9h8M9 9v6m6-6v6M8 15h8" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>',
    event: '<path d="M12 6.5l1.6 3.3 3.6.5-2.6 2.5.6 3.6-3.2-1.7-3.2 1.7.6-3.6-2.6-2.5 3.6-.5z" fill="#fff"/>',
    spot: '<path d="M12 6.8a4.6 4.6 0 1 0 4.4 6 3.6 3.6 0 1 1-4.4-6z" fill="#fff"/>',
    venue: '<circle cx="12" cy="11" r="3.2" fill="#fff"/>',
    metro: '<text x="12" y="14.6" text-anchor="middle" font-size="9.5" font-weight="800" fill="#fff" font-family="sans-serif">M</text>',
  };
  function tagHtml(color, text, dark) {
    return `<div class="smap-tag" style="background:${color};color:${dark ? '#fff' : '#1E2A4A'}">${text}<i style="border-top-color:${color}"></i></div>`;
  }
  function pinSvg(color, glyph, label) {
    const tag = label ? `<span class="smap-pin-label">${label}</span>` : '';
    return `<div class="smap-pin">${tag}<svg width="28" height="36" viewBox="0 0 24 31" aria-hidden="true">` +
      `<path d="M12 30s-9-8.6-9-17a9 9 0 0 1 18 0c0 8.4-9 17-9 17z" fill="${color}" stroke="#fff" stroke-width="1.6"/>` +
      `${GLYPH[glyph] || ''}</svg></div>`;
  }

  // ── 공통 상자(범례·레이어 토글·툴팁) ────────────────
  function wrap(el) {
    if (typeof el === 'string') el = document.getElementById(el);
    if (!el.id) el.id = 'smap' + Math.random().toString(36).slice(2, 8);
    const box = document.createElement('div');
    box.className = 'smap';
    el.parentNode.insertBefore(box, el);
    box.appendChild(el);
    const tip = document.createElement('div');
    tip.className = 'smap-tip';
    box.appendChild(tip);
    const load = document.createElement('div');
    load.className = 'smap-loading';
    load.innerHTML = '<i></i><span>지도 불러오는 중…</span>';
    box.appendChild(load);
    let last = { x: 0, y: 0 };
    box.addEventListener('mousemove', (e) => {
      const r = box.getBoundingClientRect();
      last = { x: e.clientX - r.left, y: e.clientY - r.top };
      if (tip.style.display === 'block') place();
    });
    function place() {
      const w = box.clientWidth;
      tip.style.left = Math.min(last.x + 14, w - tip.offsetWidth - 6) + 'px';
      tip.style.top = Math.max(6, last.y - tip.offsetHeight - 10) + 'px';
    }
    return {
      el, box,
      loading(t) { if (t === false) { load.remove(); return; } load.querySelector('span').textContent = t; if (!load.parentNode) box.appendChild(load); },
      showTip(html) { tip.innerHTML = html; tip.style.display = 'block'; place(); },
      hideTip() { tip.style.display = 'none'; },
    };
  }

  function legendCard(box, items, title) {
    const card = document.createElement('div');
    card.className = 'smap-legend' + (window.innerWidth > 560 ? ' open' : '');
    if (title) card.innerHTML = `<b>${title}</b>`;
    items.forEach((it) => {
      const row = document.createElement('label');
      const sw = it.swatch ? `<span class="smap-sw">${it.swatch}</span>` : '';
      if (it.group) {
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = it.group.visible;
        cb.addEventListener('change', () => it.group.show(cb.checked));
        row.appendChild(cb);
      }
      row.insertAdjacentHTML('beforeend', `${sw}<span>${it.label}</span>`);
      card.appendChild(row);
    });
    const fold = document.createElement('button');
    fold.type = 'button';
    fold.className = 'smap-fold';
    fold.textContent = '범례';
    fold.addEventListener('click', () => card.classList.toggle('open'));
    box.appendChild(fold);
    box.appendChild(card);
    return card;
  }

  // ── 수요 원(주황 형광): 두 엔진 공통 canvas ─────────────
  // 점 [위도, 경도, 크기 0~1]. 크기는 페이지가 정한다(예: 야간 매출의 제곱근). 큰 원을 먼저, 작은 원을 위에 그린다.
  const GLOW = { fill: '255,140,0', ring: '255,149,0' };
  function glowLayer(canvas, pts, s, frame) {
    const H = { visible: true, last: '' };
    const ctx = canvas.getContext('2d');
    const order = pts.slice().sort((p, q) => q[2] - p[2]);
    function draw() {
      const f = frame();
      if (!f || !f.w || !f.h) return;
      const sig = f.sig + '|' + H.visible;
      if (sig === H.last) return;
      H.last = sig;
      if (canvas.width !== f.w || canvas.height !== f.h) { canvas.width = f.w; canvas.height = f.h; }
      ctx.clearRect(0, 0, f.w, f.h);
      if (!H.visible) return;
      const scale = Math.pow(2, f.zoom - 14);
      order.forEach(([la, ln, v]) => {
        const r = (s.maxR || 34) * v * scale;
        if (r < (s.minR || 3)) return;  // 작은 상권은 생략
        const [x, y] = f.proj(la, ln);
        if (x < -r || y < -r || x > f.w + r || y > f.h + r) return;
        const a = 0.25 + 0.65 * v;
        const g = ctx.createRadialGradient(x, y, 0, x, y, r);
        g.addColorStop(0, `rgba(${GLOW.fill},${(0.55 * a).toFixed(3)})`);
        g.addColorStop(0.75, `rgba(${GLOW.fill},${(0.28 * a).toFixed(3)})`);
        g.addColorStop(1, `rgba(${GLOW.fill},${(0.12 * a).toFixed(3)})`);
        ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fillStyle = g; ctx.shadowBlur = 0; ctx.fill();
        ctx.lineWidth = r > 14 ? 2 : 1.4;
        ctx.strokeStyle = `rgba(${GLOW.ring},${(0.5 + 0.45 * v).toFixed(3)})`;
        ctx.shadowColor = 'rgba(255,140,0,0.95)'; ctx.shadowBlur = 6 + 10 * v;  // 테두리가 빛나 보이게
        ctx.stroke();
      });
      ctx.shadowBlur = 0;
    }
    (function loop() { try { draw(); } catch (e) { /* 다음 프레임에 */ } requestAnimationFrame(loop); })();
    const it = { show(v) { H.visible = v; canvas.style.display = v ? '' : 'none'; H.last = ''; draw(); return it; }, tip() { return it; }, pop() { return it; }, click() { return it; } };
    return it;
  }
  const mercY = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));

  function makeGroup(visible) {
    const g = { visible: visible !== false, items: [] };
    g.add = (it) => { g.items.push(it); it.show(g.visible); return it; };
    g.show = (v) => { g.visible = v; g.items.forEach((it) => it.show(v)); };
    return g;
  }

  // ── Leaflet 엔진 ─────────────────────────────────────
  function leafletEngine(w, o) {
    const map = L.map(w.el, { zoomControl: true, preferCanvas: true, fadeAnimation: false }).setView(o.center, o.zoom);
    w.box.classList.add(o.tiles === 'light' ? 'smap-gray' : 'smap-soft');
    const base = L.tileLayer(TILES[o.tiles] || TILES.voyager, { maxZoom: 19, attribution: ATTR }).addTo(map);
    // 기본 타일이 막힌 망이면(조각이 하나도 안 뜨고 오류만 나면) OSM 프랑스(HOT) 타일로 바꾼다
    let ok = 0, bad = 0;
    base.on('tileload', () => { ok += 1; });
    base.on('tileerror', () => {
      bad += 1;
      if (!ok && bad === 4) {
        base.remove();
        L.tileLayer(TILES.hot, { maxZoom: 19, subdomains: 'abc', attribution: ATTR + ', HOT' }).addTo(map);
      }
    });
    const item = (layer) => {
      const it = {
        layer,
        show(v) { if (v) layer.addTo(map); else layer.remove(); return it; },
        tip(h) { layer.bindTooltip(h, { sticky: true, className: 'smap-ltip', direction: 'top' }); return it; },
        pop(h) { layer.bindPopup(h, { className: 'smap-lpop' }); return it; },
        click(fn) { layer.on('click', fn); return it; },
      };
      return it;
    };
    const place = (it, g) => (g ? g.add(it) : it.show(true));
    return {
      engine: 'leaflet', raw: map,
      view(c, z) { map.setView(c, z); },
      fit(pts, pad) { map.fitBounds(L.latLngBounds(pts), { padding: [pad || 24, pad || 24] }); },
      line(pts, s, g) {
        s = s || {};
        return place(item(L.polyline(pts, { color: s.stroke || '#3D5AD6', weight: s.weight ?? 3, opacity: s.opacity ?? 0.85, dashArray: s.dash ? '8 8' : null, interactive: false })), g);
      },
      circle(c, s, g) {
        s = s || {};
        return place(item(L.circle(c, {
          radius: s.radius, color: s.stroke || '#1E2A4A', weight: s.weight ?? 1.5, opacity: s.strokeOpacity ?? 0.8,
          fill: (s.fillOpacity ?? 0) > 0, fillColor: s.fill || s.stroke || '#1E2A4A', fillOpacity: s.fillOpacity ?? 0,
          dashArray: s.dash ? '6 6' : null, interactive: !!s.interactive,
        })), g);
      },
      dot(c, s, g) {
        s = s || {};
        return place(item(L.circleMarker(c, {
          radius: s.r || 7, color: s.stroke || '#fff', weight: s.strokeWidth ?? 2, fillColor: s.fill || '#3D5AD6', fillOpacity: 1,
        })), g);
      },
      pin(c, color, glyph, label, g) {
        const icon = L.divIcon({ className: 'smap-divicon', html: pinSvg(color, glyph, label), iconSize: [28, 36], iconAnchor: [14, 34], popupAnchor: [0, -30], tooltipAnchor: [0, -30] });
        return place(item(L.marker(c, { icon, riseOnHover: true })), g);
      },
      tag(c, color, text, dark, g) {
        const icon = L.divIcon({ className: 'smap-divicon', html: tagHtml(color, text, dark), iconSize: [48, 30], iconAnchor: [24, 30], popupAnchor: [0, -28] });
        return place(item(L.marker(c, { icon, riseOnHover: true })), g);
      },
      areas(features, s, g) {
        const sc = s.stroke || '#ffffff', sw = s.strokeWeight ?? 0.6;
        const lay = L.geoJSON({ type: 'FeatureCollection', features }, {
          style: (f) => ({ color: typeof sc === 'function' ? sc(f) : sc, weight: sw, opacity: 0.9, fillColor: s.fill(f), fillOpacity: s.opacity ?? 0.55 }),
          onEachFeature: (f, l) => {
            l.bindTooltip(s.tip(f), { sticky: true, className: 'smap-ltip' });
            l.bindPopup(s.tip(f), { className: 'smap-lpop' });
            l.on('mouseover', () => l.setStyle({ weight: 2.2, color: '#1E2A4A' }));
            l.on('mouseout', () => lay.resetStyle(l));
          },
        });
        // minZoom: 그 배율 이상으로 확대했을 때만 보인다
        let want = true;
        const sync = () => { const on = want && map.getZoom() >= (s.minZoom || 0); if (on && !map.hasLayer(lay)) { lay.addTo(map); lay.bringToBack(); } else if (!on && map.hasLayer(lay)) lay.remove(); };
        map.on('zoomend', sync);
        const it = { layer: lay, show(v) { want = v; sync(); return it; }, tip() { return it; }, pop() { return it; }, click() { return it; } };
        return place(it, g);
      },
      glow(pts, s, g) {
        s = s || {};
        const pane = map.getPane('smapHeat') || map.createPane('smapHeat');
        pane.style.zIndex = 350; pane.style.pointerEvents = 'none';
        const canvas = L.DomUtil.create('canvas', 'smap-heat', pane);
        const frame = () => {
          const sz = map.getSize(), b = map.getPixelBounds();
          L.DomUtil.setPosition(canvas, map.containerPointToLayerPoint([0, 0]));
          return { w: sz.x, h: sz.y, zoom: map.getZoom(), sig: `${b.min.x},${b.min.y},${sz.x},${sz.y},${map.getZoom()}`,
            proj: (la, ln) => { const p = map.latLngToContainerPoint([la, ln]); return [p.x, p.y]; } };
        };
        return place(glowLayer(canvas, pts, s, frame), g);
      },
      zoom() { return map.getZoom(); },
      group: makeGroup,
      legend(items, title) { return legendCard(w.box, items, title); },
    };
  }

  // ── TMAP 엔진 (Tmapv2, 래스터) ───────────────────────
  function tmapEngine(w, o) {
    const T = window.Tmapv2;
    const LL = (c) => new T.LatLng(c[0], c[1]);
    const map = new T.Map(w.el.id, {
      center: LL(o.center), width: '100%', height: (w.el.clientHeight || 400) + 'px', zoom: o.zoom,
      zoomControl: true, scrollwheel: true, httpsMode: true, zIndexInfoWindow: 2000,  // HTTPS 페이지(8443)에서도 타일을 https로
    });
    let info = null, lastObjClick = 0;
    const closeInfo = () => { if (info) { info.setMap(null); info = null; } };
    const openInfo = (c, html) => {
      closeInfo();
      info = new T.InfoWindow({ position: LL(c), content: `<div class="smap-pop">${html}</div>`, type: 2, background: false, border: '0', map });
    };
    SisoMap._closeInfo = closeInfo;
    const ll = (p) => [typeof p.lat === 'function' ? p.lat() : p._lat, typeof p.lng === 'function' ? p.lng() : p._lng];
    const item = (obj, c) => {
      const it = {
        obj,
        show(v) { obj.setMap(v ? map : null); return it; },
        tip(h) {
          if (obj.addListener) {
            obj.addListener('mouseenter', () => w.showTip(h));
            obj.addListener('mouseleave', () => w.hideTip());
          }
          return it;
        },
        pop(h) { return it.click(() => openInfo(c, h)); },
        click(fn) { if (obj.addListener) obj.addListener('click', () => { lastObjClick = Date.now(); fn(); }); return it; },
      };
      return it;
    };
    const place = (it, g) => (g ? g.add(it) : it.show(true));
    const htmlMarker = (c, html, size, offset) => new T.Marker({
      position: LL(c), iconHTML: html, iconSize: new T.Size(size[0], size[1]), offset: new T.Point(offset[0], offset[1]),
    });

    // 상권 폴리곤: 화면 안 + 개수 상한으로만 그리고, 클릭은 지도 클릭 + 점-다각형 판정으로 처리
    const areaLayers = [];
    const MAX_POLYS = 450;
    function inRing(pt, ring) {
      let ins = false;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [xi, yi] = ring[i], [xj, yj] = ring[j];
        if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) ins = !ins;
      }
      return ins;
    }
    function bounds() {
      try {
        const b = map.getBounds(), sw = ll(b.getSouthWest()), ne = ll(b.getNorthEast());
        return { s: Math.min(sw[0], ne[0]), n: Math.max(sw[0], ne[0]), w: Math.min(sw[1], ne[1]), e: Math.max(sw[1], ne[1]) };
      } catch (e) { return null; }
    }
    function redrawAreas() {
      const b = bounds();
      areaLayers.forEach((A) => {
        let z = 99; try { z = map.getZoom(); } catch (e) { /* 배율을 못 읽으면 항상 */ }
        if (!A.visible || !b || z < A.minZoom) { A.drawn.forEach((p) => p.obj.setMap(null)); A.drawn = []; return; }
        const cx = (b.w + b.e) / 2, cy = (b.s + b.n) / 2;
        const vis = A.polys.filter((p) => p.bb[0] <= b.e && p.bb[2] >= b.w && p.bb[1] <= b.n && p.bb[3] >= b.s)
          .sort((p, q) => Math.hypot(p.c[0] - cx, p.c[1] - cy) - Math.hypot(q.c[0] - cx, q.c[1] - cy))
          .slice(0, MAX_POLYS);
        const keep = new Set(vis);
        A.drawn.forEach((p) => { if (!keep.has(p)) p.obj.setMap(null); });
        vis.forEach((p) => {
          if (!p.obj) {
            p.obj = new T.Polygon({ paths: p.ring.map((q) => new T.LatLng(q[1], q[0])), fillColor: p.fill, fillOpacity: A.opacity, strokeColor: p.stroke, strokeWeight: A.strokeWeight, strokeOpacity: 0.9 });
            // 폴리곤이 지도 클릭을 가로채므로 폴리곤에도 직접 건다
            try {
              p.obj.addListener('click', (e) => {
                lastObjClick = Date.now();
                const at = e && e.latLng ? ll(e.latLng) : [p.c[1], p.c[0]];
                openInfo(at, A.tip(p.f));
              });
              p.obj.addListener('mouseenter', () => w.showTip(A.tip(p.f)));
              p.obj.addListener('mouseleave', () => w.hideTip());
            } catch (err) { /* 이벤트가 없으면 지도 클릭 판정으로 */ }
          }
          p.obj.setMap(map);
        });
        A.drawn = vis;
      });
    }
    map.addListener('zoom_changed', redrawAreas);
    map.addListener('dragend', redrawAreas);
    map.addListener('click', (e) => {
      if (Date.now() - lastObjClick < 300) return;
      const p = e && e.latLng ? ll(e.latLng) : null;
      if (p) {
        for (const A of areaLayers) {
          if (!A.visible) continue;
          const hit = A.drawn.find((q) => inRing([p[1], p[0]], q.ring));
          if (hit) { openInfo(p, A.tip(hit.f)); return; }
        }
      }
      closeInfo();
    });

    return {
      engine: 'tmap', variant: 'raster', raw: map,
      view(c, z) { map.setCenter(LL(c)); map.setZoom(z); },
      fit(pts, pad) {
        const lat = pts.map((p) => p[0]), lng = pts.map((p) => p[1]);
        map.fitBounds(new T.LatLngBounds(LL([Math.min(...lat), Math.min(...lng)]), LL([Math.max(...lat), Math.max(...lng)])), pad || 24);
        redrawAreas();
      },
      line(pts, s, g) {
        s = s || {};
        return place(item(new T.Polyline({ path: pts.map(LL), strokeColor: s.stroke || '#3D5AD6', strokeWeight: s.weight ?? 3, strokeOpacity: s.opacity ?? 0.85, strokeStyle: s.dash ? 'dash' : 'solid' }), pts[0]), g);
      },
      circle(c, s, g) {
        s = s || {};
        return place(item(new T.Circle({
          center: LL(c), radius: s.radius, strokeColor: s.stroke || '#1E2A4A', strokeWeight: s.weight ?? 1.5,
          strokeOpacity: s.strokeOpacity ?? 0.8, fillColor: s.fill || s.stroke || '#1E2A4A', fillOpacity: s.fillOpacity ?? 0,
        }), c), g);
      },
      dot(c, s, g) {
        s = s || {};
        const d = (s.r || 7) * 2;
        const html = `<div class="smap-dot" style="width:${d}px;height:${d}px;background:${s.fill || '#3D5AD6'};border:${s.strokeWidth ?? 2}px solid ${s.stroke || '#fff'}"></div>`;
        return place(item(htmlMarker(c, html, [d, d], [d / 2, d / 2]), c), g);
      },
      pin(c, color, glyph, label, g) {
        return place(item(htmlMarker(c, pinSvg(color, glyph, label), [28, 36], [14, 34]), c), g);
      },
      tag(c, color, text, dark, g) {
        return place(item(htmlMarker(c, tagHtml(color, text, dark), [48, 30], [24, 30]), c), g);
      },
      areas(features, s, g) {
        const A = { visible: true, opacity: s.opacity ?? 0.55, tip: s.tip, drawn: [], polys: [], minZoom: s.minZoom || 0, strokeWeight: s.strokeWeight ?? 1 };
        const sc = s.stroke || '#ffffff';
        features.forEach((f) => {
          const geom = f.geometry;
          const polys = geom.type === 'Polygon' ? [geom.coordinates] : geom.type === 'MultiPolygon' ? geom.coordinates : [];
          polys.forEach((rings) => {
            const ring = rings[0];
            let x0 = 999, y0 = 999, x1 = -999, y1 = -999;
            ring.forEach(([x, y]) => { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); });
            A.polys.push({ f, ring, bb: [x0, y0, x1, y1], c: [(x0 + x1) / 2, (y0 + y1) / 2], fill: s.fill(f), stroke: typeof sc === 'function' ? sc(f) : sc, obj: null });
          });
        });
        areaLayers.push(A);
        const it = { show(v) { A.visible = v; redrawAreas(); return it; }, tip() { return it; }, pop() { return it; }, click() { return it; } };
        return place(it, g);
      },
      glow(pts, s, g) {
        s = s || {};
        // 바탕(z=1)·도형(z=2) 위, 마커(z=10) 아래에 끼워 넣는다. 위치는 화면 범위로 메르카토르 환산.
        const root = w.el.firstElementChild || w.el;
        const canvas = document.createElement('canvas');
        canvas.className = 'smap-heat';
        canvas.style.cssText = 'position:absolute;left:0;top:0;z-index:3;pointer-events:none';
        root.appendChild(canvas);
        const frame = () => {
          const b = bounds(); if (!b) return null;
          const W = w.el.clientWidth, Hh = w.el.clientHeight;
          const yn = mercY(b.n), ys = mercY(b.s);
          let z = 14; try { z = map.getZoom(); } catch (e) { /* 기본 */ }
          return { w: W, h: Hh, zoom: z, sig: `${b.s.toFixed(6)},${b.w.toFixed(6)},${b.n.toFixed(6)},${b.e.toFixed(6)},${W},${Hh}`,
            proj: (la, ln) => [((ln - b.w) / (b.e - b.w)) * W, ((yn - mercY(la)) / (yn - ys)) * Hh] };
        };
        return place(glowLayer(canvas, pts, s, frame), g);
      },
      zoom() { try { return map.getZoom(); } catch (e) { return o.zoom; } },
      group: makeGroup,
      legend(items, title) { return legendCard(w.box, items, title); },
    };
  }


  // ── TMAP 벡터 엔진 (Tmapv3) ───────────────────────────
  // 문서: tmapapi.tmapmobility.com Vector JS. 지도 준비(ConfigLoad) 뒤에 도형을 올린다.
  // 회전·기울기는 막는다(시연 중 지도가 돌아가지 않게). 폴리곤은 이벤트가 없어 지도 클릭·이동 + 점-다각형 판정으로 처리.
  async function tmap3Engine(w, o) {
    const T = window.Tmapv3;
    const LL = (c) => new T.LatLng(c[0], c[1]);
    // 벡터 지도는 512px 타일이라 같은 숫자에서 한 단계 더 확대돼 보인다(실측: 배율 14에서 1px = 4.29e-5°, v2는 8.58e-5°).
    // 페이지는 v2·Leaflet 기준 배율을 쓰므로 여기서 1을 빼고 읽을 때 1을 더한다.
    const ZOFF = 1;
    const zNow = () => map.getZoom() + ZOFF;
    const map = new T.Map(w.el.id, {
      center: LL(o.center), width: '100%', height: (w.el.clientHeight || 400) + 'px', zoom: o.zoom - ZOFF,
      pitch: 0, minPitch: 0, maxPitch: 0, bearing: 0, naviControl: true, scaleBar: false,
    });
    const ready = await new Promise((res) => {
      let ok = false;
      map.on('ConfigLoad', () => { ok = true; res(true); });
      setTimeout(() => { if (!ok) res(false); }, 8000);
    });
    if (!ready) { try { map.destroy(); } catch (e) { /* 무시 */ } throw new Error('Tmapv3 ConfigLoad 시간 초과'); }
    const flat = () => { try { if (map.getBearing()) map.setBearing(0); if (map.getPitch()) map.setPitch(0); } catch (e) { /* 무시 */ } };
    map.on('RotateEnd', flat); map.on('PitchEnd', flat);

    let info = null, lastObjClick = 0;
    const closeInfo = () => { if (info) { info.setMap(null); info = null; } };
    const openInfo = (c, html) => {
      closeInfo();
      info = new T.InfoWindow({ position: LL(c), content: `<div class="smap-pop">${html}</div>`, type: 2, border: '0', background: false, map });
    };
    SisoMap._closeInfo = closeInfo;
    const ll = (p) => {
      if (!p) return null;
      if (Array.isArray(p)) return [p[1], p[0]];
      if (typeof p.lat === 'function') return [p.lat(), p.lng()];
      if (p.lat != null) return [p.lat, p.lng ?? p.lon];
      if (p._lat != null) return [p._lat, p._lng];
      return null;
    };
    const evLL = (e) => ll(e && ((e.data && (e.data.lngLat || e.data.latLng)) || e.latLng || e.lngLat));
    const item = (obj, c) => {
      const it = {
        obj,
        show(v) { obj.setMap(v ? map : null); return it; },
        tip(h) {
          if (obj.on) { obj.on('mouseenter', () => w.showTip(h)); obj.on('mouseleave', () => w.hideTip()); }
          return it;
        },
        pop(h) { return it.click(() => openInfo(c, h)); },
        click(fn) { if (obj.on) obj.on('click', () => { lastObjClick = Date.now(); w.hideTip(); fn(); }); return it; },
      };
      return it;
    };
    const place = (it, g) => (g ? g.add(it) : it.show(true));
    const htmlMarker = (c, html, size, anchor) => new T.Marker({
      position: LL(c), iconHTML: html, iconSize: new T.Size(size[0], size[1]), anchor: anchor || 'bottom',
    });

    const areaLayers = [];
    const MAX_POLYS = 220;  // 휴대폰에서도 부드럽게
    function inRing(pt, ring) {
      let ins = false;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [xi, yi] = ring[i], [xj, yj] = ring[j];
        if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) ins = !ins;
      }
      return ins;
    }
    function bounds() {
      try {
        const b = map.getBounds(), sw = ll(b.getSouthWest()), ne = ll(b.getNorthEast());
        return { s: Math.min(sw[0], ne[0]), n: Math.max(sw[0], ne[0]), w: Math.min(sw[1], ne[1]), e: Math.max(sw[1], ne[1]) };
      } catch (e) { return null; }
    }
    function redrawAreas() {
      const b = bounds();
      const z = zNow();
      areaLayers.forEach((A) => {
        if (!A.visible || !b || z < A.minZoom) { A.drawn.forEach((p) => p.obj.setMap(null)); A.drawn = []; return; }
        const cx = (b.w + b.e) / 2, cy = (b.s + b.n) / 2;
        const vis = A.polys.filter((p) => p.bb[0] <= b.e && p.bb[2] >= b.w && p.bb[1] <= b.n && p.bb[3] >= b.s)
          .sort((p, q) => Math.hypot(p.c[0] - cx, p.c[1] - cy) - Math.hypot(q.c[0] - cx, q.c[1] - cy))
          .slice(0, MAX_POLYS);
        const keep = new Set(vis);
        A.drawn.forEach((p) => { if (!keep.has(p)) p.obj.setMap(null); });
        vis.forEach((p) => {
          if (!p.obj) {
            p.obj = new T.Polygon({ paths: p.ring.map((q) => new T.LatLng(q[1], q[0])), fillColor: p.fill, fillOpacity: A.opacity,
              strokeColor: p.stroke, strokeWeight: A.strokeWeight, strokeOpacity: 0.9 });
          }
          if (!A.drawn.includes(p)) p.obj.setMap(map);
        });
        A.drawn = vis;
      });
    }
    const hitArea = (p) => {
      for (const A of areaLayers) {
        if (!A.visible) continue;
        const hit = A.drawn.find((q) => p[1] >= q.bb[0] && p[1] <= q.bb[2] && p[0] >= q.bb[1] && p[0] <= q.bb[3] && inRing([p[1], p[0]], q.ring));
        if (hit) return { A, hit };
      }
      return null;
    };
    map.on('MoveEnd', redrawAreas);
    map.on('Click', (e) => {
      setTimeout(() => {  // 마커 클릭이 먼저 기록되도록 한 박자 늦게
        if (Date.now() - lastObjClick < 400) return;
        const p = evLL(e);
        const h = p && hitArea(p);
        if (h) openInfo(p, h.A.tip(h.hit.f)); else closeInfo();
      }, 0);
    });
    let hoverAt = 0;
    map.on('MouseMove', (e) => {
      if (!areaLayers.length || Date.now() - hoverAt < 60) return;
      hoverAt = Date.now();
      const p = evLL(e);
      const h = p && hitArea(p);
      if (h) w.showTip(h.A.tip(h.hit.f)); else if (w.tipFromArea) w.hideTip();
      w.tipFromArea = !!h;
    });

    return {
      engine: 'tmap', variant: 'vector', raw: map,
      view(c, z) { map.setCenter(LL(c)); map.setZoom(z - ZOFF); },
      fit(pts, pad) {
        const lat = pts.map((p) => p[0]), lng = pts.map((p) => p[1]);
        map.fitBounds(new T.LatLngBounds(LL([Math.min(...lat), Math.min(...lng)]), LL([Math.max(...lat), Math.max(...lng)])), pad || 24);
      },
      line(pts, s, g) {
        s = s || {};
        return place(item(new T.Polyline({ path: pts.map(LL), strokeColor: s.stroke || '#3D5AD6', strokeWeight: s.weight ?? 3, strokeOpacity: s.opacity ?? 0.85, strokeStyle: s.dash ? 'dash' : 'solid' }), pts[0]), g);
      },
      circle(c, s, g) {
        s = s || {};
        return place(item(new T.Circle({
          center: LL(c), radius: s.radius, strokeColor: s.stroke || '#1E2A4A', strokeWeight: s.weight ?? 1.5,
          strokeOpacity: s.strokeOpacity ?? 0.8, fillColor: s.fill || s.stroke || '#1E2A4A', fillOpacity: s.fillOpacity ?? 0,
        }), c), g);
      },
      dot(c, s, g) {
        s = s || {};
        const d = (s.r || 7) * 2;
        const html = `<div class="smap-dot" style="width:${d}px;height:${d}px;background:${s.fill || '#3D5AD6'};border:${s.strokeWidth ?? 2}px solid ${s.stroke || '#fff'}"></div>`;
        return place(item(htmlMarker(c, html, [d, d], 'center'), c), g);
      },
      pin(c, color, glyph, label, g) { return place(item(htmlMarker(c, pinSvg(color, glyph, label), [28, 36], 'bottom'), c), g); },
      tag(c, color, text, dark, g) { return place(item(htmlMarker(c, tagHtml(color, text, dark), [48, 30], 'bottom'), c), g); },
      areas(features, s, g) {
        const A = { visible: true, opacity: s.opacity ?? 0.55, tip: s.tip, drawn: [], polys: [], minZoom: s.minZoom || 0, strokeWeight: s.strokeWeight ?? 1 };
        const sc = s.stroke || '#ffffff';
        features.forEach((f) => {
          const geom = f.geometry;
          const polys = geom.type === 'Polygon' ? [geom.coordinates] : geom.type === 'MultiPolygon' ? geom.coordinates : [];
          polys.forEach((rings) => {
            const ring = rings[0];
            let x0 = 999, y0 = 999, x1 = -999, y1 = -999;
            ring.forEach(([x, y]) => { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); });
            A.polys.push({ f, ring, bb: [x0, y0, x1, y1], c: [(x0 + x1) / 2, (y0 + y1) / 2], fill: s.fill(f), stroke: typeof sc === 'function' ? sc(f) : sc, obj: null });
          });
        });
        areaLayers.push(A);
        const it = { show(v) { A.visible = v; redrawAreas(); return it; }, tip() { return it; }, pop() { return it; }, click() { return it; } };
        return place(it, g);
      },
      glow(pts, s, g) {
        s = s || {};
        // 벡터 바탕(canvas) 바로 위, 마커(z=100) 아래
        const host = w.el.querySelector('.vsm-canvas-container') || w.el;
        const canvas = document.createElement('canvas');
        canvas.className = 'smap-heat';
        canvas.style.cssText = 'position:absolute;left:0;top:0;z-index:1;pointer-events:none';
        const base = host.querySelector('.vsm-canvas');
        if (base && base.nextSibling) host.insertBefore(canvas, base.nextSibling); else host.appendChild(canvas);
        const frame = () => {
          const W = w.el.clientWidth, Hh = w.el.clientHeight;
          const c = ll(map.getCenter()), z = zNow();
          return { w: W, h: Hh, zoom: z, sig: `${c[0].toFixed(7)},${c[1].toFixed(7)},${z.toFixed(3)},${W},${Hh}`,
            proj: (la, ln) => { const p = map.realToScreen(new T.LatLng(la, ln)); return [p.x, p.y]; } };
        };
        return place(glowLayer(canvas, pts, s, frame), g);
      },
      zoom() { return zNow(); },
      group: makeGroup,
      legend(items, title) { return legendCard(w.box, items, title); },
    };
  }

  // ── TMAP 스크립트 불러오기(비동기 + 시간 제한) ────────
  // TMAP 로더는 document.write 로 본체 스크립트와 CSS를 넣는다. 비동기에서도 되도록 가로채서 head 에 붙인다.
  const loaded = {};
  function loadScript(src, ns) {
    if (loaded[src]) return loaded[src];
    loaded[src] = new Promise((resolve) => {
      if (!src) return resolve(false);
      const has = () => window[ns] && window[ns].Map && window[ns].LatLng;
      if (has()) return resolve(true);
      const origWrite = document.write;
      document.write = (html) => {
        const t = document.createElement('template');
        t.innerHTML = html || '';
        t.content.querySelectorAll('script[src], link[href]').forEach((n) => {
          if (n.tagName === 'SCRIPT') { const s = document.createElement('script'); s.src = n.src; s.async = false; document.head.appendChild(s); }
          else { const l = document.createElement('link'); l.rel = 'stylesheet'; l.href = n.href; document.head.appendChild(l); }
        });
      };
      let done = false;
      const finish = (ok) => { if (done) return; done = true; clearInterval(poll); clearTimeout(timer); document.write = origWrite; resolve(ok); };
      const poll = setInterval(() => { if (has()) finish(true); }, 100);
      const timer = setTimeout(() => finish(false), TIMEOUT_MS);
      const s = document.createElement('script');
      s.src = src;
      s.onerror = () => finish(false);
      document.head.appendChild(s);
    });
    return loaded[src];
  }

  const SisoMap = {
    pinSvg, tagHtml,
    /** @returns {Promise<object>} 지도 API (engine: 'tmap' | 'leaflet') */
    async create(el, o) {
      o = Object.assign({ center: [37.5671, 127.0095], zoom: 14, tiles: 'voyager' }, o || {});
      const w = wrap(el);
      let api = null;
      const ds = document.documentElement.dataset;
      if (ds.tmap3Src && await loadScript(ds.tmap3Src, 'Tmapv3')) {
        try { api = await tmap3Engine(w, o); } catch (e) { console.warn('TMAP 벡터 지도 실패, v2로 전환', e); w.el.innerHTML = ''; }
      }
      if (!api && ds.tmapSrc && await loadScript(ds.tmapSrc, 'Tmapv2')) {
        try { api = tmapEngine(w, o); } catch (e) { console.warn('TMAP 지도 생성 실패, Leaflet으로 전환', e); w.el.innerHTML = ''; }
      }
      if (!api) api = leafletEngine(w, o);
      w.box.dataset.engine = api.engine;
      w.box.dataset.variant = api.variant || '';
      api.loading = w.loading;
      if (!o.keepLoading) {
        if (api.variant === 'vector') {  // 벡터 바탕이 처음 그려질 때까지 '불러오는 중'을 둔다(최대 5초)
          let off = false; const hide = () => { if (!off) { off = true; w.loading(false); } };
          try { api.raw.on('Idle', hide); } catch (e) { /* 무시 */ }
          setTimeout(hide, 5000);
        } else w.loading(false);
      }
      if (api.variant === 'raster') {  // 벡터 지도는 자체 TMAP 표시가 있다
        const badge = document.createElement('div');
        badge.className = 'smap-engine';
        badge.textContent = 'TMAP';
        w.box.appendChild(badge);
      }
      return api;
    },
  };
  window.SisoMap = SisoMap;
})();
