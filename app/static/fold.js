// 긴 목록 접기(12/18 v4): [data-fold="N"] 블럭은 항목을 N개만 보이고, 블럭 아래 'N개 더 보기 ↓ / 접기 ↑' 버튼으로 접었다 편다.
// - 항목: data-fold-items 선택자(기본 .item, .ev-row). N+1개 이하면 접지 않는다.
// - 버튼은 마지막 항목 바로 뒤에 둔다(출처 같은 작은 글씨보다 위). 접을 때 블럭 머리가 화면 위로 지나가 있으면 블럭 머리로 올라간다.
(function () {
  document.querySelectorAll('[data-fold]').forEach(function (box) {
    var n = parseInt(box.getAttribute('data-fold'), 10) || 5;
    var items = [].slice.call(box.querySelectorAll(box.getAttribute('data-fold-items') || '.item, .ev-row'));
    if (items.length <= n + 1) return;
    var rest = items.slice(n);
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'fold-btn';
    function set(open) {
      rest.forEach(function (el) { el.classList.toggle('fold-hide', !open); });
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      btn.textContent = open ? '접기 ↑' : rest.length + '개 더 보기 ↓';
    }
    btn.addEventListener('click', function () {
      var open = btn.getAttribute('aria-expanded') !== 'true';
      set(open);
      if (!open && box.getBoundingClientRect().top < 0) box.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    var last = items[items.length - 1];
    last.parentNode.insertBefore(btn, last.nextSibling);
    set(false);
  });
})();
