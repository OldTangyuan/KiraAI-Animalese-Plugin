/* 音库区：已装音库、可下载目录、本机烘焙、上传 / 链接安装。 */
(function () {
  var pollTimer = null;
  var lastResult = '';

  function bankIdFor(voice) {
    return String(voice).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  }

  function setStatus(text, cls) {
    var el = document.getElementById('bank-status');
    el.className = cls || 'hint';
    el.textContent = text;
  }

  function renderBake(data) {
    var select = document.getElementById('bake-voice');
    var sources = data.sources || [];
    var current = select.value;
    if (select.options.length !== sources.length) {
      select.innerHTML = '';
      sources.forEach(function (s) {
        var opt = document.createElement('option');
        opt.value = s.kind + '|' + (s.voice || s.label);
        opt.textContent = (s.kind === 'edge' ? 'Edge · ' : '系统 · ') + s.label + (s.hint ? '（' + s.hint + '）' : '');
        select.appendChild(opt);
      });
      if (current) select.value = current;
    }
    var hint = document.getElementById('bake-hint');
    var bar = document.getElementById('bake-bar');
    var job = data.job || {};
    var deps = data.deps || {};
    var depsEl = document.getElementById('bake-deps');
    if (!(deps.edge_tts && deps.miniaudio)) {
      depsEl.style.display = 'block';
      depsEl.textContent = 'Edge 音色需要先装依赖（edge-tts、miniaudio）；系统语音不需要依赖。';
    } else {
      depsEl.style.display = 'none';
      depsEl.textContent = '';
    }
    if (!sources.length) {
      hint.textContent = '没有找到可用语音。';
      bar.style.width = '0%';
      return;
    }
    if (!job.stage) {
      hint.textContent = '约 410 个音节，几十秒到两分钟；生成后自动装好并重建试听。';
      bar.style.width = '0%';
      return;
    }
    var pct = job.total ? Math.round(job.done / job.total * 100) : 0;
    bar.style.width = pct + '%';
    if (job.error) {
      hint.textContent = '生成失败：' + job.error;
    } else if (job.stage === '完成') {
      hint.textContent = '已生成音库 ' + job.id + '（' + job.done + ' 单元）';
    } else {
      hint.textContent = job.stage + ' · ' + job.done + ' / ' + (job.total || '?') + '（' + pct + '%）';
    }
  }

  function render(data) {
    var list = document.getElementById('banks');
    list.innerHTML = '';
    var installed = data.installed || [];
    if (!installed.length) {
      list.innerHTML = '<div class="hint">还没有安装音库；先上传/下载一个，或在配置里指定音库根目录。当前会使用程序化音色。</div>';
    }
    installed.forEach(function (bank) {
      var el = document.createElement('div');
      el.className = 'bank';
      var title = document.createElement('b');
      title.textContent = bank.id;
      el.appendChild(title);
      el.appendChild(document.createTextNode(
        (bank.voice || '未知声源') + ' · ' + bank.units + ' 单元 · ' + bank.base_hz + ' Hz'
      ));
      list.appendChild(el);
    });
    renderBake(data);

    var feed = document.getElementById('feed');
    feed.innerHTML = '';
    var items = data.feed || [];
    if (items.length) {
      items.forEach(function (item) {
        var el = document.createElement('div');
        el.className = 'feed-item';
        var info = document.createElement('div');
        var title = document.createElement('b');
        title.textContent = item.id;
        info.appendChild(title);
        info.appendChild(document.createTextNode(
          (item.voice || '未知声源') + ' · ' + (item.units || '?') + ' 单元 · ' +
          (item.size ? Math.round(item.size / 1024 / 1024 * 10) / 10 + ' MB' : '')
        ));
        el.appendChild(info);
        var button = document.createElement('button');
        if (item.installed) {
          button.textContent = '已安装';
          button.disabled = true;
        } else {
          button.textContent = '下载安装';
          button.addEventListener('click', function () {
            button.disabled = true;
            button.textContent = '安装中…';
            setStatus('正在下载 ' + item.id + '…', 'hint');
            submit({ url: item.url, sha256: item.sha256, name: item.id }, function () {
              button.disabled = false;
              button.textContent = '下载安装';
            });
          });
        }
        el.appendChild(button);
        feed.appendChild(el);
      });
    } else if (data.feed_source) {
      feed.innerHTML = '<div class="hint">音库目录读取失败：' + (data.feed_error || '空') + '</div>';
    } else {
      feed.innerHTML = '<div class="hint">还没有配置「音库目录（可下载列表）」：把 catalog.json 的链接填进插件配置的 bank_feed。</div>';
    }

    if (data.error) {
      setStatus('上次安装失败：' + data.error, 'err');
    } else if (data.result) {
      setStatus('已安装音库：' + data.result + '（试听正在重建）', 'hint');
    } else {
      setStatus('', 'hint');
    }
  }

  function load() {
    return window.AnimaleseApi.banks().then(render).catch(function () {
      /* 插件还没起来时忽略 */
    });
  }

  function submit(payload, onError) {
    return window.AnimaleseApi.install(payload).then(function () {
      window.AnimaleseCommon.toast('已提交');
      watch();
    }).catch(function (err) {
      setStatus('提交失败：' + err.message, 'err');
      if (onError) onError();
    });
  }

  function watch() {
    var started = Date.now();
    clearInterval(pollTimer);
    pollTimer = setInterval(function () {
      window.AnimaleseApi.banks().then(function (data) {
        render(data);
        var job = data.job || {};
        var running = job.stage && job.stage !== '完成' && job.stage !== '失败';
        if (data.result && data.result !== lastResult) {
          lastResult = data.result;
          window.AnimaleseGallery.reset();
          window.AnimaleseGallery.load();
        }
        if (job.stage === '完成') {
          window.AnimaleseGallery.reset();
          window.AnimaleseGallery.load();
        }
        var limit = running ? 300000 : 120000;
        if (Date.now() - started > limit) clearInterval(pollTimer);
      }).catch(function () {
        clearInterval(pollTimer);
      });
    }, 1500);
  }

  function bind() {
    document.getElementById('install-zip').addEventListener('click', function () {
      var input = document.getElementById('zip-file');
      var file = input.files && input.files[0];
      if (!file) { window.AnimaleseCommon.toast('先选一个 zip'); return; }
      if (file.size > 8 * 1024 * 1024) {
        window.AnimaleseCommon.toast('zip 太大（> 8 MB），请放到插件 banks/ 下');
        return;
      }
      setStatus('上传中：' + file.name, 'hint');
      var name = file.name.replace(/\.zip$/i, '').replace(/[^A-Za-z0-9_-]/g, '-');
      file.arrayBuffer().then(function (buf) {
        return submit({ zip: window.AnimaleseCommon.toBase64(buf), name: name });
      }).then(function () {
        input.value = '';
      });
    });

    document.getElementById('install-url').addEventListener('click', function () {
      var url = document.getElementById('zip-url').value.trim();
      if (!url) { window.AnimaleseCommon.toast('先填链接'); return; }
      setStatus('已提交下载：' + url, 'hint');
      submit({ url: url }).then(function () {
        document.getElementById('zip-url').value = '';
      });
    });

    document.getElementById('bake-start').addEventListener('click', function () {
      var select = document.getElementById('bake-voice');
      var raw = select.value;
      if (!raw) { window.AnimaleseCommon.toast('没有可用的语音'); return; }
      var parts = raw.split('|');
      var kind = parts[0];
      var voice = parts.slice(1).join('|');
      setStatus('已提交生成任务：' + voice + (kind === 'edge' ? '（联网）' : ''), 'hint');
      document.getElementById('bake-start').disabled = true;
      submit({
        bake: { kind: kind, voice: voice, id: kind + '-' + bankIdFor(voice) }
      }).then(function () {
        document.getElementById('bake-start').disabled = false;
      });
    });
  }

  window.AnimaleseBanks = {
    load: load,
    bind: bind
  };
})();
