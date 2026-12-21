(function () {
  "use strict";

  var dataNode = document.getElementById("question-data");
  if (!dataNode) {
    return;
  }

  var questions = JSON.parse(dataNode.textContent || "[]");
  var answerNode = document.getElementById("answer-data");
  var answers = JSON.parse(answerNode ? answerNode.textContent || "{}" : "{}");
  var meta = document.querySelector('meta[name="csrf-token"]');
  var csrfToken = meta ? meta.content : "";
  var total = questions.length;
  var submitted = document.body.classList.contains("is-submitted");

  var stageIndex = document.getElementById("stageIndex");
  var stageType = document.getElementById("stageType");
  var stageScore = document.getElementById("stageScore");
  var stageTitle = document.getElementById("stageTitle");
  var stageBody = document.getElementById("stageBody");
  var saveState = document.getElementById("saveState");
  var sheetGrid = document.getElementById("sheetGrid");
  var sheetProgress = document.getElementById("sheetProgress");
  var answeredCountEl = document.getElementById("answeredCount");

  var currentId = null;
  var saveTimer = null;

  function isAnswered(id) {
    var value = answers[String(id)];
    return typeof value === "string" && value.trim().length > 0;
  }

  function refreshStats() {
    var done = questions.filter(function (item) {
      return isAnswered(item.id);
    }).length;
    if (sheetProgress) {
      sheetProgress.textContent = done + " / " + total;
    }
    if (answeredCountEl) {
      answeredCountEl.textContent = done;
    }
  }

  function refreshStates() {
    sheetGrid.querySelectorAll(".sheet-btn").forEach(function (button) {
      var id = button.dataset.id;
      button.classList.toggle("is-done", isAnswered(id));
      button.classList.toggle("is-current", String(currentId) === id);
    });

    document.querySelectorAll(".q-item").forEach(function (button) {
      var id = button.dataset.id;
      button.classList.toggle("is-done", isAnswered(id));
      button.classList.toggle("is-active", String(currentId) === id);
    });

    refreshStats();
  }

  function setSaveState(text, tone) {
    if (!saveState) {
      return;
    }
    saveState.textContent = text;
    if (tone) {
      saveState.dataset.tone = tone;
    } else {
      delete saveState.dataset.tone;
    }
  }

  function persist(questionId, value) {
    if (submitted) {
      return;
    }
    answers[String(questionId)] = value;
    refreshStates();
    setSaveState("正在保存…");

    fetch("/api/answer", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken
      },
      body: JSON.stringify({ question_id: questionId, response: value })
    })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("save failed");
        }
        return response.json();
      })
      .then(function () {
        setSaveState("已保存", "ok");
      })
      .catch(function () {
        setSaveState("保存失败，请检查网络", "error");
      });
  }

  function scheduleSave(questionId, value) {
    answers[String(questionId)] = value;
    refreshStates();
    setSaveState("正在保存…");
    clearTimeout(saveTimer);
    saveTimer = setTimeout(function () {
      persist(questionId, value);
    }, 600);
  }

  function buildAnswerArea(question) {
    stageBody.innerHTML = "";
    var saved = answers[String(question.id)] || "";

    if (question.qtype === "choice") {
      var multi = !!question.multi;
      var savedLetters = String(saved || "").toUpperCase().replace(/[^A-H]/g, "");

      if (multi) {
        var multiHint = document.createElement("p");
        multiHint.className = "stage-hint";
        multiHint.textContent = "多选题，请选出所有正确选项（少选、多选、错选均不得分）";
        stageBody.appendChild(multiHint);
      }

      question.options.forEach(function (option) {
        var label = document.createElement("label");
        label.className = "option";

        var letter = (option.match(/^[A-Ha-h]/) || [""])[0].toUpperCase();
        var input = document.createElement("input");
        input.type = multi ? "checkbox" : "radio";
        input.name = "option-" + question.id;
        input.value = option;
        input.checked = multi ? savedLetters.indexOf(letter) >= 0 : saved === option;
        input.disabled = submitted;
        input.addEventListener("change", function () {
          if (!multi) {
            persist(question.id, option);
            return;
          }
          var picked = [];
          document.querySelectorAll('input[name="option-' + question.id + '"]').forEach(function (box) {
            if (box.checked) {
              picked.push((box.value.match(/^[A-Ha-h]/) || [""])[0].toUpperCase());
            }
          });
          persist(question.id, picked.sort().join(""));
        });

        var text = document.createElement("span");
        text.textContent = option;

        label.appendChild(input);
        label.appendChild(text);
        stageBody.appendChild(label);
      });
      return;
    }

    var hint = document.createElement("p");
    hint.className = "stage-hint";
    hint.textContent =
      question.qtype === "math"
        ? "请写出完整解题步骤，乘方用 ^、分数用 / 表示"
        : "请分点作答，条理清晰";

    var textarea = document.createElement("textarea");
    textarea.className = "answer-input";
    textarea.rows = question.qtype === "math" ? 9 : 6;
    textarea.placeholder = "在此输入你的答案…";
    textarea.value = saved;
    textarea.disabled = submitted;
    textarea.addEventListener("input", function () {
      scheduleSave(question.id, textarea.value);
    });

    stageBody.appendChild(hint);
    stageBody.appendChild(textarea);
  }

  function showQuestion(id, focus) {
    var question = questions.filter(function (item) {
      return String(item.id) === String(id);
    })[0];
    if (!question) {
      return;
    }

    currentId = question.id;
    stageIndex.textContent = "第 " + question.number + " 题";
    stageType.textContent = question.typeLabel;
    stageType.className = "stage-type tag-" + question.qtype;
    stageScore.textContent = question.score + " 分";
    stageTitle.textContent = question.title;
    buildAnswerArea(question);
    setSaveState("答案自动保存");
    refreshStates();

    if (focus) {
      document.querySelector(".question-stage").scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function moveStep(offset) {
    var index = questions.findIndex(function (item) {
      return String(item.id) === String(currentId);
    });
    if (index < 0) {
      return;
    }
    var next = questions[index + offset];
    if (next) {
      showQuestion(next.id, true);
    }
  }

  sheetGrid.addEventListener("click", function (event) {
    var button = event.target.closest(".sheet-btn");
    if (button && !submitted) {
      showQuestion(button.dataset.id, true);
    }
  });

  document.querySelectorAll(".q-item").forEach(function (button) {
    button.addEventListener("click", function () {
      showQuestion(button.dataset.id, true);
    });
  });

  document.getElementById("prevBtn").addEventListener("click", function () {
    moveStep(-1);
  });

  document.getElementById("nextBtn").addEventListener("click", function () {
    moveStep(1);
  });

  // 草稿纸：可折叠、可拖动调整高度
  var canvas = document.getElementById("scratch");
  var context = canvas.getContext("2d");
  var scratchPanel = document.getElementById("scratchPanel");
  var toggleBtn = document.getElementById("toggleScratch");
  var resizeHandle = document.getElementById("scratchResize");
  var drawing = false;

  function snapshot() {
    if (canvas.width < 2 || canvas.height < 2) {
      return null;
    }
    return canvas.toDataURL("image/png");
  }

  function fitCanvas(keepContent) {
    if (!canvas.offsetWidth) {
      return;
    }
    var saved = keepContent ? snapshot() : null;
    var ratio = window.devicePixelRatio || 1;
    var rect = canvas.getBoundingClientRect();
    canvas.width = Math.round(rect.width * ratio);
    canvas.height = Math.round(rect.height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.lineWidth = 1.6;
    context.lineCap = "round";
    context.lineJoin = "round";
    context.strokeStyle = "#1e293b";

    if (saved) {
      var image = new Image();
      image.onload = function () {
        context.drawImage(image, 0, 0, rect.width, rect.height);
      };
      image.src = saved;
    }
  }

  function position(event) {
    var rect = canvas.getBoundingClientRect();
    return {
      x: event.clientX - rect.left,
      y: event.clientY - rect.top
    };
  }

  // 计算当前栏内草稿纸画布最多能有多高（给题库列表留出空间）
  function availableCanvasHeight() {
    var column = scratchPanel.parentElement;
    if (!column) {
      return 420;
    }
    var columnHeight = column.getBoundingClientRect().height;
    var panelHeight = scratchPanel.getBoundingClientRect().height;
    var canvasHeight = canvas.getBoundingClientRect().height;
    var chrome = Math.max(0, panelHeight - canvasHeight);
    var reserved = 230;
    return Math.max(110, Math.min(520, columnHeight - chrome - reserved));
  }

  canvas.addEventListener("pointerdown", function (event) {
    drawing = true;
    canvas.setPointerCapture(event.pointerId);
    var point = position(event);
    context.beginPath();
    context.moveTo(point.x, point.y);
  });

  canvas.addEventListener("pointermove", function (event) {
    if (!drawing) {
      return;
    }
    var point = position(event);
    context.lineTo(point.x, point.y);
    context.stroke();
  });

  canvas.addEventListener("pointerup", function () {
    drawing = false;
  });

  canvas.addEventListener("pointercancel", function () {
    drawing = false;
  });

  toggleBtn.addEventListener("click", function () {
    var collapsed = scratchPanel.classList.toggle("collapsed");
    toggleBtn.textContent = collapsed ? "展开" : "收起";
    if (!collapsed) {
      var limit = availableCanvasHeight();
      var current = parseFloat(canvas.style.height) || 170;
      canvas.style.height = Math.min(current, limit) + "px";
      fitCanvas(true);
    }
  });

  var resizing = false;
  var resizeStartY = 0;
  var resizeStartHeight = 0;
  var resizeMaxHeight = 460;

  resizeHandle.addEventListener("pointerdown", function (event) {
    resizing = true;
    resizeStartY = event.clientY;
    resizeStartHeight = canvas.getBoundingClientRect().height;
    resizeMaxHeight = availableCanvasHeight();
    resizeHandle.setPointerCapture(event.pointerId);
  });

  resizeHandle.addEventListener("pointermove", function (event) {
    if (!resizing) {
      return;
    }
    var next = Math.min(resizeMaxHeight, Math.max(110, resizeStartHeight + event.clientY - resizeStartY));
    canvas.style.height = next + "px";
  });

  resizeHandle.addEventListener("pointerup", function () {
    if (!resizing) {
      return;
    }
    resizing = false;
    fitCanvas(true);
  });

  document.getElementById("clearScratch").addEventListener("click", function () {
    context.clearRect(0, 0, canvas.width, canvas.height);
  });

  var resizeTimer = null;
  window.addEventListener("resize", function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (!scratchPanel.classList.contains("collapsed")) {
        var limit = availableCanvasHeight();
        var current = parseFloat(canvas.style.height) || 170;
        if (current > limit) {
          canvas.style.height = limit + "px";
        }
      }
      fitCanvas(true);
    }, 200);
  });

  fitCanvas(false);

  // 计算器
  var calcDisplay = document.getElementById("calcDisplay");
  var calcKeys = document.getElementById("calcKeys");
  var calcExpression = "";
  var calcError = false;

  function parseExpression(tokens) {
    var cursor = 0;

    function peek() {
      return tokens[cursor];
    }

    function take() {
      return tokens[cursor++];
    }

    function parseAtom() {
      var token = take();
      if (token === "-") {
        return -parseAtom();
      }
      if (token === "+") {
        return parseAtom();
      }
      if (token === "(") {
        var inner = parseSum();
        if (peek() === ")") {
          take();
        }
        return inner;
      }
      if (token === undefined) {
        return NaN;
      }
      return parseFloat(token);
    }

    function parseProduct() {
      var value = parseAtom();
      while (peek() === "*" || peek() === "/" || peek() === "%") {
        var operator = take();
        var right = parseAtom();
        if (operator === "*") {
          value *= right;
        } else if (operator === "/") {
          value = right === 0 ? NaN : value / right;
        } else {
          value = right === 0 ? NaN : value % right;
        }
      }
      return value;
    }

    function parseSum() {
      var value = parseProduct();
      while (peek() === "+" || peek() === "-") {
        var operator = take();
        var right = parseProduct();
        value = operator === "+" ? value + right : value - right;
      }
      return value;
    }

    return parseSum();
  }

  function calculate(text) {
    var tokens = text.match(/(\d+\.?\d*|\.\d+|[+\-*/%()])/g);
    if (!tokens) {
      return null;
    }
    var value = parseExpression(tokens);
    return Number.isFinite(value) ? Math.round(value * 1e10) / 1e10 : null;
  }

  function renderCalc(text) {
    calcDisplay.textContent = text || "0";
  }

  calcKeys.addEventListener("click", function (event) {
    var button = event.target.closest(".calc-key");
    if (!button) {
      return;
    }
    var key = button.dataset.key;

    if (calcError && key !== "clear") {
      calcExpression = "";
      calcError = false;
    }

    if (key === "clear") {
      calcExpression = "";
      calcError = false;
      renderCalc("0");
      return;
    }

    if (key === "back") {
      calcExpression = calcExpression.slice(0, -1);
      renderCalc(calcExpression);
      return;
    }

    if (key === "=") {
      if (!calcExpression) {
        return;
      }
      var result = calculate(calcExpression);
      if (result === null) {
        calcError = true;
        renderCalc("错误");
        return;
      }
      calcExpression = String(result);
      renderCalc(calcExpression);
      return;
    }

    calcExpression += key;
    renderCalc(calcExpression);
  });

  // 交卷确认
  var submitForm = document.getElementById("submitForm");
  if (submitForm) {
    submitForm.addEventListener("submit", function (event) {
      var done = questions.filter(function (item) {
        return isAnswered(item.id);
      }).length;
      var left = total - done;
      var tip = left > 0
        ? "还有 " + left + " 道题未作答，确定要交卷吗？交卷后不能修改答案。"
        : "确定要交卷吗？交卷后不能修改答案。";
      if (!window.confirm(tip)) {
        event.preventDefault();
      }
    });
  }

  // 初始化：交卷后清空题目列表，优先显示第一道未作答题目
  if (submitted) {
    stageIndex.textContent = "已交卷";
    stageType.textContent = "";
    stageScore.textContent = "";
    stageTitle.textContent = "本场考试已结束";
    stageBody.innerHTML = '<p class="stage-hint">答案已提交，题目列表已清空，成绩以管理员公布为准。</p>';
    var prevBtnEl = document.getElementById("prevBtn");
    var nextBtnEl = document.getElementById("nextBtn");
    if (prevBtnEl) { prevBtnEl.style.display = "none"; }
    if (nextBtnEl) { nextBtnEl.style.display = "none"; }
    setSaveState("已交卷，答案不可修改");
    return;
  }

  var firstUnanswered = questions.filter(function (item) {
    return !isAnswered(item.id);
  })[0];
  if (questions.length) {
    showQuestion((firstUnanswered || questions[0]).id, false);
  } else {
    stageBody.innerHTML = '<p class="stage-hint">题库为空，请先到「上传资料」页面导入试题。</p>';
  }
})();
