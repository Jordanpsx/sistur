/* Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved */

/**
 * IAChatUI — lógica compartilhada do chat do Assistente de IA.
 *
 * Única fonte de verdade para renderização de mensagens (rich text, fontes,
 * ferramentas usadas) e para o fluxo de envio/erro do POST /admin/ia/perguntar.
 * Usado tanto pela página cheia (admin/ia/chat.html) quanto pelo widget
 * flutuante (_ia_chat_widget.html) — cada um chama IAChatUI.mount() com os
 * próprios elementos DOM e nomes de classe CSS.
 *
 * Erros do backend (mensagem vazia, sessão expirada, IA desabilitada, ou o
 * loop de ferramentas atingindo o limite de rodadas) chegam todos como
 * {ok: false, erro: "..."} e são renderizados com a classe de erro (vermelha)
 * — nenhuma resposta fica silenciosamente em branco.
 */
window.IAChatUI = (function () {
  "use strict";

  function escapeHtml(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function formatInline(text) {
    return escapeHtml(text)
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");
  }

  function renderRichText(text, richClass) {
    const lines = String(text || "").split(/\r?\n/);
    let html = '<div class="' + (richClass || "ia-chat-rich") + '">';
    let inList = false;
    const closeList = () => {
      if (inList) {
        html += "</ul>";
        inList = false;
      }
    };

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) {
        closeList();
        continue;
      }

      const heading = line.match(/^#{1,3}\s+(.+)$/);
      if (heading) {
        closeList();
        html += "<h3>" + formatInline(heading[1]) + "</h3>";
        continue;
      }

      const bullet = line.match(/^[-*]\s+(.+)$/);
      if (bullet) {
        if (!inList) {
          html += "<ul>";
          inList = true;
        }
        html += "<li>" + formatInline(bullet[1]) + "</li>";
        continue;
      }

      closeList();
      html += "<p>" + formatInline(line) + "</p>";
    }
    closeList();
    html += "</div>";
    return html;
  }

  /**
   * Monta um chat interativo num conjunto de elementos DOM.
   *
   * @param {Object} cfg
   * @param {string} cfg.perguntarUrl - URL de POST /admin/ia/perguntar.
   * @param {HTMLElement} cfg.messagesEl - Container das mensagens.
   * @param {HTMLElement|null} cfg.emptyEl - Placeholder removido na 1ª mensagem.
   * @param {HTMLFormElement} cfg.formEl - Form de envio.
   * @param {HTMLTextAreaElement} cfg.inputEl - Campo de texto.
   * @param {HTMLButtonElement} cfg.sendEl - Botão de enviar.
   * @param {Object} [cfg.classes] - Override de nomes de classe CSS (a página
   *     cheia usa nomes curtos — msg/sources/tools — o widget usa o prefixo
   *     ia-chat-*; os defaults abaixo são os do widget).
   * @param {HTMLElement|null} [cfg.toggleEl] - Botão que abre/fecha o painel
   *     (só o widget flutuante define isso).
   * @param {HTMLElement|null} [cfg.panelEl] - Painel a abrir/fechar.
   * @param {HTMLElement|null} [cfg.closeEl] - Botão de fechar o painel.
   * @param {HTMLSelectElement|null} [cfg.modeloEl] - Seletor de modelo. Quando
   *     presente, o valor escolhido vai no payload; o servidor revalida
   *     contra a lista da função (nunca confiar só neste select).
   * @param {Function|null} [cfg.onExchange] - Callback (mensagem, resposta)
   *     chamado após cada rodada bem-sucedida — usado para autosave do
   *     histórico da conversa.
   * @returns {Object} Handles: addMessage, addSources, addTools,
   *     clearMessages, renderHistorico, getHistorico, setHistorico.
   */
  function mount(cfg) {
    const {
      perguntarUrl,
      messagesEl,
      emptyEl,
      formEl,
      inputEl,
      sendEl,
      toggleEl = null,
      panelEl = null,
      closeEl = null,
      modeloEl = null,
      onExchange = null,
    } = cfg;

    const cls = Object.assign(
      {
        msg: "ia-chat-msg",
        rich: "ia-chat-rich",
        sources: "ia-chat-sources",
        sourcesTitle: "ia-chat-sources-title",
        sourceLink: "ia-chat-source-link",
        tools: "ia-chat-tools",
        dotsWrap: "ia-chat-dots",
      },
      cfg.classes || {}
    );

    let historico = [];
    let emptyRef = emptyEl;

    const scrollToBottom = () => {
      messagesEl.scrollTop = messagesEl.scrollHeight;
    };

    const addMessage = (texto, tipo) => {
      if (emptyRef) {
        emptyRef.remove();
        emptyRef = null;
      }
      const div = document.createElement("div");
      div.className = cls.msg + " " + tipo;
      if (tipo === "bot") {
        div.innerHTML = renderRichText(texto, cls.rich);
      } else {
        div.textContent = texto;
      }
      messagesEl.appendChild(div);
      scrollToBottom();
      return div;
    };

    const addSources = (fontes) => {
      if (!Array.isArray(fontes) || !fontes.length) return;
      const wrap = document.createElement("div");
      wrap.className = cls.sources;
      const title = document.createElement("div");
      title.className = cls.sourcesTitle;
      title.textContent = "Fontes";
      wrap.appendChild(title);

      for (const fonte of fontes) {
        const node = document.createElement(fonte.url ? "a" : "div");
        node.className = cls.sourceLink;
        if (fonte.url) node.href = fonte.url;
        const strong = document.createElement("strong");
        strong.textContent = fonte.title || "Fonte";
        node.appendChild(strong);
        if (fonte.subtitle) {
          const span = document.createElement("span");
          span.textContent = fonte.subtitle;
          node.appendChild(span);
        }
        wrap.appendChild(node);
      }
      messagesEl.appendChild(wrap);
      scrollToBottom();
    };

    const addTools = (tools) => {
      if (!Array.isArray(tools) || !tools.length) return;
      const nomes = tools.map((tool) => tool.nome).filter(Boolean).join(", ");
      if (!nomes) return;
      const div = document.createElement("div");
      div.className = cls.tools;
      div.append("Ferramentas usadas: ");
      const code = document.createElement("code");
      code.textContent = nomes;
      div.appendChild(code);
      messagesEl.appendChild(div);
      scrollToBottom();
    };

    const clearMessages = () => {
      messagesEl.innerHTML = "";
      historico = [];
    };

    const renderHistorico = (mensagens) => {
      clearMessages();
      for (const m of mensagens || []) {
        if (m && m.role === "user") addMessage(m.content, "user");
        else if (m && m.role === "assistant") addMessage(m.content, "bot");
      }
      historico = (mensagens || [])
        .filter((m) => m && (m.role === "user" || m.role === "assistant"))
        .map((m) => ({ role: m.role, content: m.content }));
    };

    const getHistorico = () => historico.slice();
    const setHistorico = (arr) => {
      historico = Array.isArray(arr) ? arr.slice() : [];
    };

    const resizeInput = () => {
      inputEl.style.height = "auto";
      inputEl.style.height = Math.min(inputEl.scrollHeight, 160) + "px";
    };

    inputEl.addEventListener("input", resizeInput);
    inputEl.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        formEl.requestSubmit();
      }
    });

    formEl.addEventListener("submit", async (event) => {
      event.preventDefault();
      const mensagem = inputEl.value.trim();
      if (!mensagem) return;

      addMessage(mensagem, "user");
      inputEl.value = "";
      resizeInput();
      sendEl.disabled = true;

      const pensando = addMessage("", "bot");
      pensando.innerHTML =
        '<span class="' + cls.dotsWrap + '"><span>●</span><span>●</span><span>●</span></span>';

      try {
        const resp = await fetch(perguntarUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            mensagem,
            historico,
            // O servidor revalida contra a lista da função — este campo é
            // conveniência de UI, nunca a fonte de autorização.
            modelo: modeloEl ? modeloEl.value || null : null,
          }),
        });
        const data = await resp.json();
        pensando.remove();

        if (data.ok) {
          addMessage(data.resposta, "bot");
          addSources(data.fontes);
          addTools(data.tool_calls);
          historico.push({ role: "user", content: mensagem });
          historico.push({ role: "assistant", content: data.resposta });
          if (typeof onExchange === "function") onExchange(mensagem, data.resposta);
        } else {
          // Cobre todo erro estruturado do backend: mensagem vazia, sessão
          // expirada, IA desabilitada/indisponível, ou o loop de ferramentas
          // atingindo o limite de rodadas (LLMService retorna erro explícito
          // nesse caso — nunca mais uma resposta vazia sem explicação).
          addMessage(data.erro || "Erro ao consultar o assistente.", "erro");
        }
      } catch (err) {
        pensando.remove();
        addMessage("Falha de rede ao consultar o assistente.", "erro");
      } finally {
        sendEl.disabled = false;
        inputEl.focus();
      }
    });

    if (toggleEl && panelEl) {
      const setOpen = (open) => {
        panelEl.classList.toggle("open", open);
        panelEl.setAttribute("aria-hidden", open ? "false" : "true");
        toggleEl.setAttribute("aria-expanded", open ? "true" : "false");
        if (open) window.setTimeout(() => inputEl.focus(), 80);
      };

      toggleEl.addEventListener("click", () => {
        setOpen(!panelEl.classList.contains("open"));
      });

      if (closeEl) {
        closeEl.addEventListener("click", () => setOpen(false));
      }

      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && panelEl.classList.contains("open")) {
          setOpen(false);
          toggleEl.focus();
        }
      });
    }

    return { addMessage, addSources, addTools, clearMessages, renderHistorico, getHistorico, setHistorico };
  }

  /**
   * Monta a barra lateral de conversas salvas (favoritos + recentes),
   * ligada a uma instância de `mount()`. Persiste no backend
   * (GET/POST /admin/ia/chats, POST /admin/ia/chats/<id>/favorite) — a
   * conversa sobrevive a reload de página.
   *
   * @param {Object} cfg
   * @param {string} cfg.listUrl - GET que retorna {favoritos, recentes}.
   * @param {string} cfg.saveUrl - POST que cria/atualiza a sessão atual.
   * @param {Function} cfg.favoriteUrl - (id) => URL de POST .../favorite.
   * @param {Function} cfg.renameUrl - (id) => URL de PATCH .../titulo.
   * @param {HTMLElement} cfg.containerEl - Onde renderizar as listas.
   * @param {HTMLElement|null} [cfg.newChatBtn] - Botão "nova conversa".
   * @param {Object} cfg.chatUI - Retorno de `mount()` — usado para carregar
   *     e ler o histórico da conversa atual.
   * @returns {Object} Handles: refresh, salvarAtual.
   */
  function mountHistory(cfg) {
    const { listUrl, saveUrl, favoriteUrl, renameUrl, containerEl, newChatBtn = null, chatUI } = cfg;

    let currentId = null;
    let salvando = false;

    const itemMarkup = (chat) => {
      const item = document.createElement("div");
      item.className = "ia-chat-hist-item" + (chat.id === currentId ? " active" : "");

      const titulo = document.createElement("button");
      titulo.type = "button";
      titulo.className = "ia-chat-hist-titulo";
      titulo.textContent = chat.titulo || "Conversa";
      titulo.addEventListener("click", () => {
        currentId = chat.id;
        chatUI.renderHistorico(chat.historico);
        refresh();
      });
      item.appendChild(titulo);

      const estrela = document.createElement("button");
      estrela.type = "button";
      estrela.className = "ia-chat-hist-star" + (chat.favorito ? " active" : "");
      estrela.title = chat.favorito ? "Remover dos favoritos" : "Favoritar";
      estrela.setAttribute("aria-label", estrela.title);
      estrela.textContent = chat.favorito ? "★" : "☆";
      estrela.addEventListener("click", async (event) => {
        event.stopPropagation();
        const resp = await fetch(favoriteUrl(chat.id), { method: "POST" });
        const data = await resp.json();
        if (!data.ok) {
          alert(data.erro || "Não foi possível favoritar esta conversa.");
          return;
        }
        refresh();
      });
      item.appendChild(estrela);

      if (typeof renameUrl === "function") {
        const editar = document.createElement("button");
        editar.type = "button";
        editar.className = "ia-chat-hist-edit";
        editar.title = "Renomear conversa";
        editar.setAttribute("aria-label", "Renomear conversa");
        editar.textContent = "✎";
        editar.addEventListener("click", async (event) => {
          event.stopPropagation();
          const novoTitulo = window.prompt("Novo título da conversa:", chat.titulo || "");
          if (novoTitulo === null) return; // cancelado
          const limpo = novoTitulo.trim();
          if (!limpo || limpo === chat.titulo) return;

          const resp = await fetch(renameUrl(chat.id), {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ titulo: limpo }),
          });
          const data = await resp.json();
          if (!data.ok) {
            alert(data.erro || "Não foi possível renomear esta conversa.");
            return;
          }
          refresh();
        });
        item.appendChild(editar);
      }

      return item;
    };

    const renderGrupo = (titulo, chats) => {
      if (!chats.length) return null;
      const grupo = document.createElement("div");
      grupo.className = "ia-chat-hist-grupo";
      const label = document.createElement("div");
      label.className = "ia-chat-hist-grupo-label";
      label.textContent = titulo;
      grupo.appendChild(label);
      for (const chat of chats) grupo.appendChild(itemMarkup(chat));
      return grupo;
    };

    const render = (favoritos, recentes) => {
      containerEl.innerHTML = "";
      const grupoFav = renderGrupo("Favoritos", favoritos);
      const grupoRec = renderGrupo("Recentes", recentes);
      if (grupoFav) containerEl.appendChild(grupoFav);
      if (grupoRec) containerEl.appendChild(grupoRec);
      if (!grupoFav && !grupoRec) {
        const vazio = document.createElement("div");
        vazio.className = "ia-chat-hist-vazio";
        vazio.textContent = "Nenhuma conversa salva ainda.";
        containerEl.appendChild(vazio);
      }
    };

    const refresh = async () => {
      try {
        const resp = await fetch(listUrl);
        const data = await resp.json();
        render(data.favoritos || [], data.recentes || []);
      } catch (err) {
        // Falha ao listar histórico não deve travar o chat em si.
      }
    };

    const salvarAtual = async () => {
      const historico = chatUI.getHistorico();
      if (!historico.length || salvando) return;
      salvando = true;
      try {
        const resp = await fetch(saveUrl, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: currentId, historico }),
        });
        const data = await resp.json();
        if (data.ok) {
          currentId = data.chat.id;
          refresh();
        }
      } catch (err) {
        // Autosave é best-effort — a conversa continua funcionando na tela
        // mesmo se a persistência falhar momentaneamente.
      } finally {
        salvando = false;
      }
    };

    if (newChatBtn) {
      newChatBtn.addEventListener("click", () => {
        currentId = null;
        chatUI.clearMessages();
      });
    }

    refresh();

    return { refresh, salvarAtual };
  }

  return { mount, mountHistory, escapeHtml, formatInline, renderRichText };
})();
