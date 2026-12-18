// 회색 설명 글씨는 기본으로 숨기고 ⓘ 버튼(누르기·마우스 올리기)으로 보이게 한다.
// - 대상: 본문의 p.muted · div.muted 중 24자 이상인 설명 문단(표·줄·경고·버튼·링크 안의 글씨와 .keep은 제외)
// - 카드(.card·section)마다 ⓘ 하나: 카드 제목 옆에 붙이고, 누르면 그 카드의 설명이 모두 펼쳐진다.
//   제목이 없으면 첫 설명 자리에 작은 'ⓘ 설명'.
// - 다시 누르거나 바깥을 누르면 닫힘. 화면 읽기 프로그램용으로 button + aria-expanded.
// - 직접 만든 정보 버튼(.info-btn[aria-controls])도 같은 방식으로 동작한다.
// - 펼친 설명은 버튼 옆이 아니라 언제나 그 블럭(.card·section·form)의 가장 아래에 보인다(12/18 v2).
//   블럭 안에 [data-hint-end] 가 있으면 그 안의 맨 아래(예: 홈 행사 카드처럼 사진과 글이 나란한 블럭).
(function () {
  var SKIP = 'td, th, .tr-row, label, .alert, button, a, summary, .tag, nav, footer, .app-upd, .info-pop, .hint-pop, .keep, [data-keep], table, .item, .a2hs, .balance-card, .cnt-m, form .check';
  var fine = window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  var all = [];
  var BOX = '.card, section, form, .tr-block';

  // 설명 문단들을 블럭 맨 아래로 옮긴다(여러 개면 원래 순서대로)
  function toBottom(box, pops) {
    if (!box || box === document.body) return;
    var end = box.querySelector('[data-hint-end]') || box;
    pops.forEach(function (p) { end.appendChild(p); });
  }

  function set(btn, on, pinned) {
    btn._pops.forEach(function (p) { p.hidden = !on; });
    btn.setAttribute('aria-expanded', on ? 'true' : 'false');
    btn.dataset.pinned = on && pinned ? '1' : '';
  }

  function wire(btn, pops) {
    btn._pops = pops;
    all.push(btn);
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      set(btn, pops[0].hidden || !btn.dataset.pinned, true);
    });
    if (fine) {
      btn.addEventListener('mouseenter', function () { if (pops[0].hidden) set(btn, true, false); });
      btn.addEventListener('mouseleave', function () { if (!btn.dataset.pinned) set(btn, false, false); });
    }
  }

  document.querySelectorAll('.info-btn[aria-controls]').forEach(function (btn) {
    var pop = document.getElementById(btn.getAttribute('aria-controls'));
    if (!pop) return;
    toBottom(btn.closest(BOX), [pop]);
    wire(btn, [pop]);
  });

  var groups = [], n = 0;
  document.querySelectorAll('main p.muted, main div.muted').forEach(function (el) {
    if (el.closest(SKIP) || el.id) return;
    if (el.querySelector('a, button, input, select, textarea, form, img, canvas, svg, table, .num')) return;
    if ((el.textContent || '').trim().length < 24) return;
    el.id = 'hint' + (++n);
    el.classList.add('hint-pop');
    el.hidden = true;
    var box = el.closest(BOX) || el.parentNode;
    var g = groups.filter(function (x) { return x.box === box; })[0];
    if (g) { g.pops.push(el); return; }
    groups.push({ box: box, pops: [el] });
  });

  groups.forEach(function (g) {
    var first = g.pops[0];
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'hint-btn';
    btn.setAttribute('aria-controls', g.pops.map(function (p) { return p.id; }).join(' '));
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-label', '설명 보기');
    var head = g.box.querySelector && g.box !== document.body ? g.box.querySelector('h1, h2, h3, [data-hint-head]') : null;
    if (!head && g.box.classList && g.box.classList.contains('tr-block')) head = g.box.querySelector('b');
    if (head && !head.querySelector('.hint-btn') && (head.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING)) {
      btn.textContent = 'ⓘ';
      head.appendChild(btn);
    } else {
      btn.textContent = 'ⓘ 설명';
      btn.classList.add('hint-line');
      first.parentNode.insertBefore(btn, first);
    }
    wire(btn, g.pops);
    toBottom(g.box, g.pops);
  });

  document.addEventListener('click', function (e) {
    all.forEach(function (btn) {
      if (btn.getAttribute('aria-expanded') !== 'true') return;
      if (btn._pops.some(function (p) { return p.contains(e.target); }) || e.target === btn) return;
      set(btn, false, false);
    });
  });
})();
