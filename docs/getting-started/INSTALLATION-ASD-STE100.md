# Installation and Usage Guide (ASD-STE100)

## 1. Introduction

This document describes how to install and use the ITL Control Plane CLI (`itlc`).

The CLI logs in to ITlusions Keycloak. The CLI also configures kubectl to use OIDC authentication.

## 2. Prerequisites

Make sure that these items are installed:

- Python 3.10 or later
- pip
- git (only for the source installation)
- kubectl

Make sure that your computer can connect to `https://sts.itlusions.com`.

## 3. Install the CLI

### 3.1 Install from source

1. Open a terminal.
2. Clone the repository:
   ```bash
   git clone https://github.com/ITlusions/ITL.ControlPlane.CLI.git
   ```
3. Go to the repository folder:
   ```bash
   cd ITL.ControlPlane.CLI
   ```
4. Install the CLI:
   ```bash
   pip install .
   ```

### 3.2 Install optional extras

Use an extra only when you need its commands.

| Extra | Command | Adds |
|-------|---------|------|
| `arm` | `pip install ".[arm]"` | `itlc arm` commands |
| `policy` | `pip install ".[policy]"` | `itlc policy` commands |
| `seed` | `pip install ".[seed]"` | `itlc seed` commands |
| `all` | `pip install ".[all]"` | All extras |

Without an extra, the related command shows an install message and stops.

### 3.3 Check the installation

Run this command:

```bash
itlc --version
```

The command shows the version number. The version is 2.0.0.

## 4. Configure kubectl for OIDC

1. Make sure that kubectl is installed.
2. Run this command:
   ```bash
   itlc configure oidc
   ```
3. Wait until the command finishes. The command writes the cluster and user entries to your kubeconfig file.

| Option | Description |
|--------|-------------|
| `--cluster-name TEXT` | Sets the kubectl context name. |
| `--server URL` | Sets the Kubernetes API server URL. |
| `--no-test` | Skips the authentication test. |
| `--python-only` | Sets up the Python OIDC contexts only. |

The command installs kubelogin when kubelogin is missing.

If the installation fails, install kubelogin manually from `https://github.com/int128/kubelogin`. Name the file `kubectl-oidc_login`. On Windows, name the file `kubectl-oidc_login.exe`.

Make sure that kubectl finds the file. Run `kubectl plugin list` to check.

## 5. Log in

### 5.1 Log in with a browser

1. Run this command:
   ```bash
   itlc login
   ```
2. Select your account in the browser window.
3. Wait until the terminal shows `Authentication successful!`.

The `login` command accepts these options:

| Option | Description |
|--------|-------------|
| `--realm TEXT` | Sets the Keycloak realm. The default is `itlusions`. |
| `--keycloak-url URL` | Sets the Keycloak URL. The default is `https://sts.itlusions.com`. |

### 5.2 Log in without a browser

Use this method on a computer without a browser.

1. Run this command:
   ```bash
   itlc login --device
   ```
2. Open the URL that the terminal shows. Use a computer that has a browser.
3. Enter the code that the terminal shows.
4. Wait until the terminal shows `Authentication successful!`.

WARNING: The device login fails with `unauthorized_client` when the Keycloak client does not allow the device grant. Ask the Keycloak administrator to enable the device grant.

### 5.3 Check your identity

Run this command:

```bash
itlc whoami
```

The command shows your username, email, name, and realm.

### 5.4 Log out

Run this command:

```bash
itlc logout
```

## 6. Use kubectl

Run kubectl commands as usual. For example:

```bash
kubectl get nodes
```

When your token expires, kubelogin opens the browser again.

## 7. Use the kubectl itl plugin

The plugin file `scripts/kubectl-itl.py` sends `kubectl itl` commands to `itlc`. The `itlc` command must be on the PATH.

### 7.1 Install on Linux or WSL

1. Copy the plugin file:
   ```bash
   cp scripts/kubectl-itl.py ~/.local/bin/kubectl-itl
   ```
2. Make the file executable:
   ```bash
   chmod +x ~/.local/bin/kubectl-itl
   ```
3. Check the plugin:
   ```bash
   kubectl itl --help
   ```

### 7.2 Install on Windows

kubectl finds only `.exe` plugin files on Windows. Build the plugin file first.

1. Install PyInstaller:
   ```powershell
   pip install pyinstaller
   ```
2. Build the plugin file:
   ```powershell
   pyinstaller --onefile scripts\kubectl-itl.py --name kubectl-itl
   ```
3. Copy the file to the plugin folder:
   ```powershell
   Copy-Item .\dist\kubectl-itl.exe "$HOME\.kubectl\plugins\"
   ```
4. Check the plugin:
   ```powershell
   kubectl itl --help
   ```

## 8. Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `KEYCLOAK_URL` | `https://sts.itlusions.com` | Keycloak server URL. |
| `KEYCLOAK_REALM` | `itlusions` | Keycloak realm. |
| `KEYCLOAK_CLIENT_ID` | None | Service account client ID. |
| `CONTROLPLANE_API_URL` | `http://localhost:8081` | API Gateway URL. |

No environment variable holds a token or a client secret. Run `itlc login` for resource commands. For a service account, pass the secret with `--client-secret-file PATH` or `--client-secret-stdin` to `itlc get-token`. For a script that cannot use the login session, pass the token on stdin with `--token-stdin`.

## 9. Troubleshooting

| Symptom | Action |
|---------|--------|
| `itlc` is not found. | Make sure that the Python scripts folder is on the PATH. Open a new terminal. |
| kubectl does not find `oidc-login`. | Install kubelogin. See section 4. |
| Device login returns `unauthorized_client`. | Ask the Keycloak administrator to enable the device grant. |
| The browser does not open. | Copy the URL from the terminal. Open the URL in your browser. |
| Requests fail behind a proxy. | Set the `HTTP_PROXY` and `HTTPS_PROXY` variables. Then run the command again. |

## 10. Security

- The CLI does not store passwords.
- The CLI connects to Keycloak over HTTPS.

## 11. Get help

- Run `itlc --help` to show all commands.
- Report problems at `https://github.com/ITlusions/ITL.ControlPlane.CLI/issues`.
