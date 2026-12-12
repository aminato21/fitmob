(() => {
  const root = document.documentElement;
  const themeButton = document.querySelector("[data-theme-toggle]");
  const themeColor = document.querySelector('meta[name="theme-color"]');
  if (themeButton) {
    const updateLabel = () => {
      const light = root.dataset.theme === "light";
      themeButton.setAttribute("aria-label", light ? "Use dark theme" : "Use light theme");
      themeButton.dataset.mode = light ? "light" : "dark";
      if (themeColor) themeColor.content = light ? "#fff9f1" : "#061526";
    };
    updateLabel();
    themeButton.addEventListener("click", () => {
      root.dataset.theme = root.dataset.theme === "dark" ? "light" : "dark";
      try { localStorage.setItem("runstead-theme", root.dataset.theme); } catch {}
      updateLabel();
      window.dispatchEvent(new Event("runstead-theme-change"));
    });
  }

  const weekButtons = [...document.querySelectorAll("[data-week]")];
  const selectWeek = (index) => {
    weekButtons.forEach(button => button.setAttribute("aria-pressed", String(button.dataset.week === index)));
    document.querySelectorAll("[data-week-panel]").forEach(panel => {
      panel.hidden = panel.dataset.weekPanel !== index;
    });
    document.querySelectorAll("[data-point]").forEach(point => {
      point.classList.toggle("selected", point.dataset.point === index);
    });
  };
  weekButtons.forEach(button => button.addEventListener("click", () => selectWeek(button.dataset.week)));
  document.querySelectorAll("[data-latest]").forEach(button => button.addEventListener("click", () => {
    const last = weekButtons.at(-1);
    selectWeek(last.dataset.week);
    last.focus({preventScroll:true});
  }));

  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const question = document.getElementById("coach-question");
  const messageCount = document.querySelector("[data-message-count]");
  if (question) {
    const updateCount = () => {
      question.style.height = "auto";
      question.style.height = question.scrollHeight + "px";
      if (messageCount) messageCount.textContent = question.value.length.toLocaleString();
    };
    question.addEventListener("input", updateCount);
    window.addEventListener("pageshow", () => requestAnimationFrame(updateCount));
    document.querySelectorAll("[data-coach-prompt]").forEach((button) => {
      button.addEventListener("click", () => {
        question.value = button.dataset.coachPrompt;
        updateCount();
        question.focus();
        question.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
      });
    });
    updateCount();
  }
  for (const form of document.querySelectorAll("form[data-confirm]")) {
    form.addEventListener("submit", event => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  }

  // Keep the bottom bar out of the keyboard's way in Safari and standalone mode.
  if (window.visualViewport) {
    const updateKeyboard = () => {
      const typing = document.activeElement.matches("input,textarea");
      const shrunk = window.visualViewport.height < window.innerHeight * .78;
      root.classList.toggle("editing", typing && shrunk && window.visualViewport.scale === 1);
    };
    window.visualViewport.addEventListener("resize", updateKeyboard);
    document.addEventListener("focusin", updateKeyboard);
    document.addEventListener("focusout", () => requestAnimationFrame(updateKeyboard));
  }

  const palette = () => {
    const styles = getComputedStyle(root);
    return {
      text: styles.getPropertyValue("--muted").trim(),
      line: styles.getPropertyValue("--line").trim(),
      teal: styles.getPropertyValue("--teal-ink").trim(),
      cyan: styles.getPropertyValue("--cyan-ink").trim(),
      violet: styles.getPropertyValue("--violet-ink").trim(),
      coral: styles.getPropertyValue("--coral-ink").trim(),
    };
  };

  const readData = (id) => {
    const node = document.getElementById(id);
    if (!node) return [];
    try { return JSON.parse(node.textContent); } catch (_) { return []; }
  };

  const chartStates = new WeakMap();
  const drawChart = (canvas, data, kind = "bar", reverse = false) => {
    if (!canvas || !data.length) return;
    const ctx = canvas.getContext("2d");
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 320;
    const height = canvas.clientHeight || 180;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    ctx.scale(ratio, ratio);
    const colors = palette();
    const pad = { left: 34, right: 26, top: 14, bottom: 28 };
    const chartW = width - pad.left - pad.right;
    const chartH = height - pad.top - pad.bottom;
    const values = data.map((item) => Number(item.value)).filter(Number.isFinite);
    if (!values.length) return;
    const min = kind === "bar" ? 0 : Math.min(...values) * .96;
    const max = Math.max(...values) * 1.04 || 1;
    const y = (value) => {
      const normal = (value - min) / Math.max(.001, max - min);
      return pad.top + (reverse ? normal : 1 - normal) * chartH;
    };
    ctx.clearRect(0, 0, width, height);
    ctx.strokeStyle = colors.line;
    ctx.fillStyle = colors.text;
    ctx.font = '12px system-ui';
    ctx.lineWidth = 1;
    for (let i = 0; i < 4; i++) {
      const gy = pad.top + (chartH / 3) * i;
      ctx.beginPath(); ctx.moveTo(pad.left, gy); ctx.lineTo(width - pad.right, gy); ctx.stroke();
    }
    if (kind === "bar") {
      const slot = chartW / data.length;
      const barW = Math.max(7, slot * .58);
      const gradient = ctx.createLinearGradient(0, pad.top, 0, pad.top + chartH);
      gradient.addColorStop(0, colors.teal);
      gradient.addColorStop(1, colors.cyan);
      data.forEach((item, index) => {
        const value = Number(item.value) || 0;
        const x = pad.left + index * slot + (slot - barW) / 2;
        const top = y(value);
        ctx.fillStyle = gradient;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x, top, barW, pad.top + chartH - top, 5);
        else ctx.rect(x, top, barW, pad.top + chartH - top);
        ctx.fill();
      });
    } else {
      const step = data.length > 1 ? chartW / (data.length - 1) : chartW;
      const gradient = ctx.createLinearGradient(pad.left, 0, width - pad.right, 0);
      gradient.addColorStop(0, colors.violet);
      gradient.addColorStop(1, kind === "walk" ? colors.coral : colors.cyan);
      ctx.strokeStyle = gradient; ctx.lineWidth = 3; ctx.lineJoin = "round";
      ctx.beginPath();
      data.forEach((item, index) => {
        const px = pad.left + index * step;
        const py = y(Number(item.value));
        if (index === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      });
      ctx.stroke();
      data.forEach((item, index) => {
        ctx.fillStyle = colors.violet;
        ctx.beginPath(); ctx.arc(pad.left + index * step, y(Number(item.value)), 3.5, 0, Math.PI * 2); ctx.fill();
      });
    }
    const pointX = (index) => {
      if (kind === "bar") {
        const slot = chartW / data.length;
        return pad.left + index * slot + slot / 2;
      }
      const step = data.length > 1 ? chartW / (data.length - 1) : chartW;
      return pad.left + (data.length === 1 ? chartW / 2 : index * step);
    };
    chartStates.set(canvas, {
      points: data.map((item, index) => ({
        x: pointX(index),
        y: y(Number(item.value)),
        item,
      })),
    });
    const labelIndexes = data.length <= 5 ? data.map((_, i) => i) : [0, Math.floor(data.length / 2), data.length - 1];
    ctx.fillStyle = colors.text; ctx.textAlign = "center";
    labelIndexes.forEach((index) => {
      const x = pad.left + (data.length === 1 ? chartW / 2 : (chartW / Math.max(1, data.length - (kind === "bar" ? 0 : 1))) * (kind === "bar" ? index + .5 : index));
      const raw = String(data[index].label || "");
      ctx.fillText(raw.length > 8 ? raw.slice(5) : raw, x, height - 8);
    });
  };

  const drawAll = () => {
    drawChart(document.getElementById("weekly-chart"), readData("weekly-chart-data"), "bar");
    drawChart(document.getElementById("pace-chart"), readData("pace-chart-data"), "line", true);
    drawChart(document.getElementById("walk-chart"), readData("walk-chart-data"), "walk", true);
  };
  requestAnimationFrame(drawAll);
  window.addEventListener("resize", drawAll);
  window.addEventListener("runstead-theme-change", drawAll);

  const chartUnit = (canvas) => {
    if (canvas.id === "weekly-chart") return "km";
    if (canvas.id === "pace-chart") return "min/km";
    if (canvas.id === "walk-chart") return "walk breaks";
    return "";
  };
  document.querySelectorAll("canvas.chart").forEach((canvas) => {
    const wrap = canvas.closest(".chart-wrap");
    if (!wrap) return;
    const tooltip = document.createElement("div");
    tooltip.className = "chart-tooltip";
    wrap.appendChild(tooltip);
    const show = (event) => {
      const state = chartStates.get(canvas);
      if (!state || !state.points.length) return;
      const rect = canvas.getBoundingClientRect();
      const pointerX = event.clientX - rect.left;
      const nearest = state.points.reduce((best, point) =>
        Math.abs(point.x - pointerX) < Math.abs(best.x - pointerX) ? point : best
      );
      const value = Number(nearest.item.value);
      const shown = Number.isInteger(value) ? value : value.toFixed(2);
      tooltip.textContent = `${nearest.item.label}: ${shown} ${chartUnit(canvas)}`.trim();
      tooltip.style.left = `${Math.max(82, Math.min(rect.width - 82, nearest.x))}px`;
      tooltip.style.top = `${Math.max(30, nearest.y)}px`;
      tooltip.classList.add("visible");
    };
    canvas.addEventListener("pointermove", show);
    canvas.addEventListener("pointerdown", show);
    canvas.addEventListener("pointerleave", (event) => {
      if (event.pointerType !== "touch") tooltip.classList.remove("visible");
    });
    document.addEventListener("pointerdown", (event) => {
      if (!wrap.contains(event.target)) tooltip.classList.remove("visible");
    });
  });

  const busyButtons = new Map();
  document.querySelectorAll("[data-loading-form]").forEach((form) => {
    form.addEventListener("submit", () => {
      const overlay = document.querySelector(".loading-overlay");
      if (overlay) overlay.classList.add("active");
      const button = form.querySelector('button[type="submit"], button:not([type])');
      const status = overlay?.querySelector("[data-loading-status]");
      if (status) status.textContent = button?.dataset.loadingText || "Working on your request…";
      if (button) {
        busyButtons.set(button, [...button.childNodes].map((node) => node.cloneNode(true)));
        button.disabled = true;
        button.textContent = button.dataset.loadingText || "Working…";
      }
    });
  });
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    document.querySelector(".loading-overlay")?.classList.remove("active");
    busyButtons.forEach((children, button) => {
      button.replaceChildren(...children);
      button.disabled = false;
    });
    busyButtons.clear();
  });
  const openLinkedDisclosure = () => {
    const target = document.getElementById(window.location.hash.slice(1));
    if (target?.tagName === "DETAILS") target.open = true;
  };
  window.addEventListener("hashchange", openLinkedDisclosure);
  openLinkedDisclosure();

  document.querySelectorAll("[data-dropzone]").forEach((dropzone) => {
    const fileInput = dropzone.querySelector("[data-file-input]");
    const fileLabel = dropzone.querySelector("[data-file-label]");
    if (!fileInput) return;
    ["dragenter", "dragover"].forEach((eventName) => dropzone.addEventListener(eventName, (event) => { event.preventDefault(); dropzone.classList.add("dragging"); }));
    ["dragleave", "drop"].forEach((eventName) => dropzone.addEventListener(eventName, (event) => { event.preventDefault(); dropzone.classList.remove("dragging"); }));
    dropzone.addEventListener("drop", (event) => {
      if (event.dataTransfer.files.length) {
        fileInput.files = event.dataTransfer.files;
        fileInput.dispatchEvent(new Event("change"));
      }
    });
    fileInput.addEventListener("change", () => {
      if (fileLabel && fileInput.files.length) fileLabel.textContent = fileInput.files.length > 1
        ? fileInput.files.length + " files selected" : fileInput.files[0].name;
    });
  });

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
  }
})();
