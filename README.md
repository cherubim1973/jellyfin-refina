# Jellyfin-refina v1.1 🎬✨

[![Python](https://img.shields.io/badge/Python-3.11-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Modern_Async-009688.svg)](https://fastapi.tiangolo.com/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg)](https://www.docker.com/)
[![Port](https://img.shields.io/badge/Port-8585-indigo.svg)](#regras-de-rede-e-portas)
[![i18n](https://img.shields.io/badge/Idiomas-PT--BR%20|%20EN--US%20|%20ES--ES-purple.svg)](#idiomas-suportados-i18n)

**Jellyfin-refina** é uma aplicação web completa desenvolvida em Python (FastAPI + SQLite + Tailwind Dark Mode) projetada para catalogação rápida, auditoria de integridade do acervo (duplicatas, saúde de legendas para Bazarr, arquivos de baixa resolução), sincronização de capas em lote com TMDB e curadoria inteligente com inteligência artificial generativa (Google Gemini), além de integração direta com trailers oficiais no YouTube.

> **Desenvolvido por Cherubim1973**

---

## 📋 Sumário
1. [Novidades da v1.1](#-novidades-da-v11)
2. [Regras de Rede e Portas](#-regras-de-rede-e-portas)
3. [Premissa de Diretórios e Mapeamento](#-premissa-de-diretórios-e-mapeamento)
4. [Principais Recursos](#-principais-recursos)
5. [Idiomas Suportados (i18n)](#-idiomas-suportados-i18n)
6. [Stack Tecnológica](#-stack-tecnológica)
7. [Estrutura do Projeto](#-estrutura-do-projeto)
8. [Como Subir com Docker Compose](#-como-subir-com-docker-compose)
9. [Deploy em Produção via Portainer Stack](#-deploy-em-produção-via-portainer-stack)
10. [Versionamento no GitHub Privado](#-versionamento-no-github-privado)
11. [Segurança Implementada](#-segurança-implementada)

---

## 🆕 Novidades da v1.1

- **Inicialização Plug-and-Play no Docker (`entrypoint.sh` + `gosu`)**: O container inicia como `root` apenas na entrada para garantir `mkdir -p /app/data && chown -R 10001:10001 /app/data` e transfere imediatamente a execução do Uvicorn para o usuário restrito `appuser` (UID 10001).
- **Limpeza Automática de Órfãos no SQLite**: Ao finalizar a varredura de um diretório, registros cujo `file_path` não exista mais em disco são removidos automaticamente, mantendo o Dashboard 100% sincronizado com os arquivos reais.
- **Parser de Títulos Aprimorado**: Limpeza precisa de anos entre parênteses/colchetes e remoção de parênteses soltos/residuais (corrigindo casos como `"Coraline ("` e `"Cash Out ("`), além de fallback inteligente de pasta para episódios de séries.
- **Detecção Avançada de Legendas `.srt`**: Reconhecimento preciso de variações como `.pt-BR.srt`, `.por.srt`, `.pt.srt` e `.en.srt` (além de subpastas `Subs/`, `Subtitles/` e `Legendas/`), sem falsos positivos entre episódios.
- **Agrupamento de Séries & Duplicados Preciso**: Séries são agrupadas por título normalizado e episódios distintos da mesma série não geram falsos positivos no auditor de duplicados.
- **Sincronização TMDB em Lote em Segundo Plano**: Tarefa assíncrona via `BackgroundTasks` (`/api/metadata/sync-tmdb` e `/api/metadata/sync-tmdb/status`) que busca capas/pôsteres e metadados faltantes automaticamente após a varredura ou configuração da chave.
- **Busca em Tempo Real & Filtro por Status**: Campo de busca instantânea por nome/ano e filtro por status (`Todos`, `Sem Capa`, `Sem Legenda`) nas listagens `/movies`, `/series` e `/shows`, com exibição direta das capas TMDB.
- **Seletor Multi-Idioma (i18n) com Bandeiras SVG**: Suporte completo para Português (`pt-BR`), English (`en-US`) e Español (`es-ES`), persistido no SQLite (com fallback para cookie), propagado dinamicamente para as buscas no TMDB e instruções obrigatórias de idioma nos prompts do Gemini (`/recommend`).
- **Identidade Visual & Favicon SVG**: Novo ícone vetorial em `app/static/favicon.svg` nas abas do navegador e rodapé atualizado (`Jellyfin-refina v1.1` / `Desenvolvido por Cherubim1973`).

---

## 🌐 Regras de Rede e Portas

A aplicação foi rigorosamente configurada para operar na porta **8585** (`PORT=8585`).

O sistema possui uma trava de segurança em código que impede explicitamente o uso das seguintes portas já alocadas pelo ecossistema multimídia do host:
`80, 81, 443, 3000, 5055, 6767, 7878, 8096, 8191, 8989, 9000, 9091, 9696 e 51413`.

---

## 📁 Premissa de Diretórios e Mapeamento

O **Jellyfin-refina** adota uma convenção simples e direta para o mapeamento de volumes no Docker Compose:

- **Estrutura Padrão do Servidor**:
  - Caminho no Host: `/jellynux/media`
  - Caminho no Contêiner: `/media`
- **Subpastas Recomendadas**:
  - `/jellynux/media/filmes` &rarr; no contêiner: `/media/filmes`
  - `/jellynux/media/series` &rarr; no contêiner: `/media/series`
  - `/jellynux/media/shows` &rarr; no contêiner: `/media/shows`

> [!NOTE]
> **Utiliza outro diretório no seu servidor?**
> Ajuste o volume no `docker-compose.yml` para apontar sua pasta de mídia para `/media`:
> ```yaml
> volumes:
>   - ./data:/app/data
>   - /SEU/CAMINHO/DE/MIDIA:/media
> ```

---

## 🚀 Principais Recursos

- **Fluxo de Autenticação Seguro**: Setup inicial para criação única do administrador, senhas com `bcrypt` (12 rounds) e cookies `HttpOnly` + `SameSite=Lax`.
- **Navegador Visual de Diretórios no Servidor**: Modal interativo (`/api/fs/browse`) com proteção contra Path Traversal (`Path.resolve()`).
- **Scanner Inteligente & Limpeza de Órfãos**: Varredura recursiva de `.mp4`, `.mkv`, `.avi`, `.mov`, `.m4v`, `.webm`, extração limpa de título/ano/episódio, detecção multi-idioma de `.srt` e remoção automática de órfãos.
- **Catálogo com Busca Instantânea e Filtros**: Busca em tempo real por nome ou ano, filtros por resolução, legendas `.srt` e status (`Todos`, `Sem Capa`, `Sem Legenda`) em `/movies`, `/series` e `/shows`.
- **Metadados Ricos TMDB + Batch Sync & YouTube**: Capas em alta definição, elenco, sinopses no idioma ativo, **Watch Trailer** direto para o YouTube e sincronização em lote em segundo plano.
- **Auditor de Acervo**: Espaço consumido, contagem precisa de duplicados (sem falsos positivos em séries), itens sem legenda `.srt` e itens em baixa resolução.
- **Curadoria IA ("O Que Assistir Hoje?")**: Rota `/recommendations` (e `/recommend`) integrada ao Google Gemini respondendo obrigatoriamente no idioma selecionado.

---

## 🌍 Idiomas Suportados (i18n)

O menu superior exibe o seletor **Idioma** (ao lado de **Configurações**) com bandeiras SVG para:
- **Português (BR)** — `pt-BR` (padrão)
- **English (US)** — `en-US`
- **Español (ES)** — `es-ES`

A preferência é gravada na tabela `settings` do SQLite (chave `app_language`) com fallback em cookie (`jellyfin_refina_lang`), traduzindo toda a interface Jinja2 e ajustando automaticamente o parâmetro `language` do TMDB e o idioma de resposta do Gemini.

---

## 🛠️ Stack Tecnológica

- **Backend**: Python 3.11, FastAPI, Uvicorn, SQLAlchemy, Bcrypt, HTTPX, ItsDangerous.
- **Banco de Dados**: SQLite persistente (`/app/data/jellyfin_refina.db`).
- **Frontend**: HTML5, Jinja2 (i18n global), Tailwind CSS (via CDN), Font Awesome 6, JavaScript assíncrono, Favicon SVG.
- **Container**: Imagem `python:3.11-slim` com `entrypoint.sh`, `gosu`, usuário restrito `appuser` (UID 10001) e `HEALTHCHECK` interno.

---

## 📁 Estrutura do Projeto

```
jelly-refina-app/
├── app/
│   ├── config.py                 # Configurações e proteção de portas
│   ├── database.py               # Conexão SQLite / SQLAlchemy
│   ├── i18n.py                   # Dicionário i18n (pt-BR, en-US, es-ES) e persistência
│   ├── models.py                 # Modelos ORM (User, MediaItem, Setting)
│   ├── schemas.py                # Validação Pydantic
│   ├── auth.py                   # Criptografia Bcrypt e cookies de sessão
│   ├── scanner.py                # Parser de títulos, legendas .srt e limpeza de órfãos
│   ├── metadata_service.py       # TMDB (individual e lote), Gemini e fallbacks
│   ├── templating.py             # Motor Jinja2 com injeção global de i18n
│   ├── main.py                   # Ponto de entrada FastAPI (v1.1.0)
│   ├── routes/
│   │   ├── auth_routes.py        # Setup inicial, Login e Logout
│   │   ├── dashboard_routes.py   # Dashboard, agrupamento de séries e auditor sem falsos positivos
│   │   ├── directories_routes.py # Diretórios, explorador seguro e disparo de scan + TMDB batch
│   │   ├── media_routes.py       # Catálogos, filtros, detalhes e APIs de sync TMDB em lote
│   │   ├── ai_routes.py          # Curadoria IA (/recommendations e /recommend) multi-idioma
│   │   └── settings_routes.py    # Chaves de API e troca de idioma (/language)
│   ├── static/
│   │   ├── favicon.svg           # Ícone SVG azul/roxo do Jellyfin-refina
│   │   ├── css/custom.css        # Tema escuro elegante Jellyfin
│   │   └── js/app.js             # Busca em tempo real (nome/ano), dropdown de idioma e modal
│   └── templates/
│       ├── base.html             # Navbar com seletor de idioma, favicon e rodapé v1.1
│       ├── setup.html            # Primeiro acesso
│       ├── login.html            # Tela de autenticação
│       ├── dashboard.html        # Visão geral e Auditor de Acervo
│       ├── directories.html      # Diretórios, modal Procurar e relatório de varredura
│       ├── media_list.html       # Catálogo com capas, busca nome/ano e filtro por status
│       ├── media_detail.html     # Detalhes, pôster, Watch Trailer e IA
│       ├── recommendations.html  # "O que assistir hoje?"
│       └── settings.html         # Configurações de API Keys
├── data/                         # Volume do banco SQLite persistente
├── entrypoint.sh                 # Ajuste automático de permissões em /app/data e privilege drop
├── Dockerfile                    # Build slim com gosu, porta 8585 e HEALTHCHECK
├── docker-compose.yml            # Mapeamento 8585:8585 e volumes
├── requirements.txt              # Dependências Python
└── README.md                     # Documentação completa
```

---

## 🐳 Como Subir com Docker Compose

```bash
docker compose up -d --build
```

Acesse no navegador:
👉 **`http://localhost:8585`**

---

## 📦 Deploy em Produção via Portainer Stack

1. Acesse o **Portainer** &rarr; selecione seu Environment (Local).
2. Vá em **Stacks** &rarr; clique em **Add Stack** e nomeie como `jellyfin-refina`.
3. Cole a configuração abaixo:

```yaml
services:
  jellyfin-refina:
    image: jellyfin-refina:latest
    container_name: jellyfin-refina
    restart: unless-stopped
    ports:
      - "8585:8585"
    environment:
      - PORT=8585
      - SECRET_KEY=gere_uma_chave_segura_aqui
      - DATA_DIR=/app/data
      - GEMINI_API_KEY=
      - TMDB_API_KEY=
    volumes:
      - ./data:/app/data
      - /jellynux/media:/media
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:8585/health"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s
```

4. Clique em **Deploy the stack** e acesse `http://IP-DO-SEU-SERVIDOR:8585`.

---

## 🔒 Versionamento no GitHub Privado

O repositório utiliza `.gitignore` e `.dockerignore` para impedir o envio de `.env`, bases `.db`/`.sqlite`, logs e mídias locais.

---

## 🛡️ Segurança Implementada

1. **Path Traversal Protection**: O explorador de diretórios (`/api/fs/browse`) valida caminhos canônicos com `Path.resolve()`.
2. **Non-Root Docker Execution (`gosu`)**: `entrypoint.sh` ajusta apenas as permissões de `/app/data` na entrada e executa o servidor sob `appuser` (UID 10001).
3. **Senhas Fortes com Bcrypt**: Hashes gerados com 12 salt rounds.
4. **Proteção de Sessão**: Cookies assinados criptograficamente com `HttpOnly` e `SameSite=Lax`.
5. **Prevenção de Colisão de Portas**: Bloqueio explícito das portas reservadas do ecossistema multimídia.
