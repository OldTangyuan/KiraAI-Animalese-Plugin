/* 音色库：当前配置 + 已装好音库的预设。缺音库的预设后端不会返回。 */
(function () {
  var tries = 0;

  function render(data) {
    var profiles = data.profiles || [];
    var current = profiles.filter(function (p) { return p.id === '_current'; })[0];
    var others = profiles.filter(function (p) { return p.id !== '_current'; });
    var generated = data.generated || 0;
    var expected = data.expected || profiles.length;

    var status = document.getElementById('status');
    status.textContent = '已生成 ' + generated + ' / ' + expected + ' 条试听';
    status.className = 'pill' + (generated >= expected ? ' ok' : ' warn');
    document.getElementById('demo-line').textContent =
      '试听台词：' + (data.demo || '') + '（' + (data.rate || 0) + ' Hz 预览）';

    if (current) {
      document.getElementById('cur-name').textContent =
        current.name + ' · ' + (current.source || '—');
      document.getElementById('cur-meta').textContent =
        '音高 ' + current.pitch_hz + ' Hz · 语速 ' + current.speed + ' 音节/秒 · 音色 ' + current.timbre +
        (current.fallback ? ' · 音库缺失，已回落程序化音色' : '');
      var box = document.getElementById('cur-player');
      box.innerHTML = '';
      if (current.preview) {
        window.AnimaleseCommon.previewBlock(current, box);
      } else {
        box.innerHTML = '<div class="pending">当前配置的试听还在生成…</div>';
      }
    }

    var grid = document.getElementById('grid');
    grid.innerHTML = '';
    others.forEach(function (item) {
      var card = document.createElement('div');
      card.className = 'voice';

      var head = document.createElement('div');
      head.className = 'voice-head';
      var name = document.createElement('div');
      name.className = 'voice-name';
      name.textContent = item.name;
      var src = document.createElement('div');
      src.className = 'voice-src mono';
      src.textContent = item.source || '';
      head.appendChild(name);
      head.appendChild(src);
      card.appendChild(head);

      var meta = document.createElement('div');
      meta.className = 'voice-meta';
      meta.appendChild(window.AnimaleseCommon.chip(item.pitch_hz + ' Hz'));
      meta.appendChild(window.AnimaleseCommon.chip(item.speed + ' /s'));
      meta.appendChild(window.AnimaleseCommon.chip(item.timbre));
      meta.appendChild(window.AnimaleseCommon.chip(
        item.fallback ? '程序化回落' : '音库就绪',
        item.fallback ? 'warn' : 'ok'
      ));
      card.appendChild(meta);

      if (item.preview) {
        window.AnimaleseCommon.previewBlock(item, card);
      } else {
        var wait = document.createElement('div');
        wait.className = 'pending';
        wait.textContent = '试听生成中…';
        card.appendChild(wait);
      }

      var use = document.createElement('div');
      use.className = 'hint';
      use.textContent = '配置里的「音色预设」填 ' + item.id;
      card.appendChild(use);
      grid.appendChild(card);
    });

    if (generated < expected && tries < 25) {
      tries += 1;
      setTimeout(load, 1200);
    }
  }

  function load() {
    return window.AnimaleseApi.voices().then(render).catch(function (err) {
      var status = document.getElementById('status');
      status.textContent = '读取失败：' + err.message;
      status.className = 'pill warn';
    });
  }

  window.AnimaleseGallery = {
    load: load,
    reset: function () { tries = 0; }
  };
})();
