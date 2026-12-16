/* 页面共用的小工具：提示条、标签、波形、试听块。 */
(function () {
  var toastEl = document.getElementById('toast');
  var toastTimer = null;

  function toast(text) {
    toastEl.textContent = text;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove('show'); }, 2600);
  }

  function chip(text, cls) {
    var el = document.createElement('span');
    el.className = 'pill' + (cls ? ' ' + cls : '');
    el.textContent = text;
    return el;
  }

  function decodeWav(payload) {
    var bin = atob(payload.wav);
    var bytes = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return {
      bytes: bytes,
      url: URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' })),
      duration: payload.duration
    };
  }

  function drawWave(canvas, bytes) {
    var ctx = canvas.getContext('2d');
    var w = canvas.width, h = canvas.height;
    ctx.clearRect(0, 0, w, h);
    var samples = new Int16Array(bytes.buffer, 44, Math.max(0, (bytes.length - 44) >> 1));
    var bars = 48, step = Math.max(1, Math.floor(samples.length / bars));
    var grad = ctx.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, '#a78bfa');
    grad.addColorStop(0.5, '#818cf8');
    grad.addColorStop(1, '#22d3ee');
    ctx.fillStyle = grad;
    for (var i = 0; i < bars; i++) {
      var peak = 0;
      for (var j = i * step; j < Math.min(samples.length, (i + 1) * step); j++) {
        var v = Math.abs(samples[j]);
        if (v > peak) peak = v;
      }
      var bh = Math.max(1, (peak / 32768) * (h - 2));
      ctx.fillRect(i * (w / bars), (h - bh) / 2, w / bars - 1.5, bh);
    }
  }

  /* 一张卡片：波形 + 试听按钮 + 时长。音频渲染后立刻预取，
   * 这样点按钮时只是 play()，不会因为异步等待丢掉用户手势。 */
  function previewBlock(entry, box) {
    var canvas = document.createElement('canvas');
    canvas.className = 'wave';
    canvas.width = 560;
    canvas.height = 30;
    box.appendChild(canvas);
    var row = document.createElement('div');
    row.className = 'row';
    var button = document.createElement('button');
    button.textContent = '试听';
    button.disabled = true;
    var audio = document.createElement('audio');
    audio.controls = true;
    audio.preload = 'auto';
    audio.style.display = 'none';
    row.appendChild(button);
    row.appendChild(audio);
    box.appendChild(row);

    var status = document.createElement('div');
    status.className = 'pending';
    status.textContent = '载入试听…';
    box.appendChild(status);

    window.AnimaleseApi.preview(entry.id).then(function (payload) {
      var wav = decodeWav(payload);
      audio.src = wav.url;
      drawWave(canvas, wav.bytes);
      status.className = 'hint';
      status.textContent = '时长 ' + wav.duration + ' s';
      button.disabled = false;
      button.addEventListener('click', function () {
        audio.style.display = 'block';
        audio.currentTime = 0;
        var p = audio.play();
        if (p && p.catch) p.catch(function (err) { toast('播放失败：' + err.message); });
      });
    }).catch(function (err) {
      status.className = 'err';
      status.textContent = '试听读取失败：' + err.message;
    });
  }

  function toBase64(buffer) {
    var bytes = new Uint8Array(buffer);
    var bin = '';
    for (var i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(bin);
  }

  window.AnimaleseCommon = {
    toast: toast,
    chip: chip,
    previewBlock: previewBlock,
    toBase64: toBase64
  };
})();
