# Tot — o escriba da sessão do PC

<p align="center"><img src="tot.png" alt="Tot" width="320"></p>

O Tot é irmão do Hórus (o vigia local, repositório separado): enquanto o Hórus vigia, o Tot escreve. Coletor feito pela Teto (assistente de IA) e pelo Victor: amostra temperatura de CPU/GPU e RAM a cada 30 s e o top 5 de processos a cada 60 s; ao desligar, grava um relatório Markdown da sessão em `~/Teto/relatorios/` (com cópia local em `~/.local/state/tot/historico/`, mantendo os últimos 30). Se a sincronização não terminar antes do desligamento, os relatórios pendentes são reenviados no próximo ligamento.

Roda como serviço de usuário do systemd (`tot.service`, executando `tot.py`), sem sudo e só leitura: não mata processos nem altera configuração.

O relatório traz data, pico e média de temperatura/RAM, disco mais cheio, alertas do Hórus e o top 5 de processos por CPU/RAM/GPU. Sessões curtas sem alertas geram uma versão resumida.

## Instalar / remover

```bash
./instalar.sh     # instala e já inicia o serviço
./desinstalar.sh  # remove serviço e script
```

## O que adaptar

- A pasta `~/Teto/` é a pasta compartilhada entre o PC e a Teto; troque pelos caminhos que fizerem sentido no seu setup (quem lê os relatórios é um leitor do outro lado — esse lado não está neste repo).
- Sensores: CPU via hwmon e GPU via `nvidia-smi`; em outra máquina, confira se os sensores existem.

## Segurança

Nada aqui contém dados pessoais, credenciais ou endereços de rede — só código-fonte genérico. Configuração local nunca deve ser versionada.
