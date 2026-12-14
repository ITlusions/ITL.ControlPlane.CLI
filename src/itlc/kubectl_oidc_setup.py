#!/usr/bin/env python3
"""
ITlusions Kubernetes OIDC Setup Tool

This module automatically installs and configures kubectl with OIDC authentication
for ITlusions Kubernetes clusters using Keycloak.
"""

import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from .integrity import (
    IntegrityError,
    normalize_sha256,
    parse_published_sha256,
    require_https,
    sha256_bytes,
    sha256_file,
    verify_sha256,
)

# kubectl version pinned for installs. Bump deliberately (its own commit). The SHA256 for each
# download is read from the published .sha256 file for this exact version and platform.
KUBECTL_VERSION = "v1.37.4"

# kubelogin (int128) version pinned for manual installs. Bump deliberately (its own commit).
KUBELOGIN_VERSION = "v1.35.2"

# Pinned SHA256 digests for kubelogin release assets, keyed by asset file name, for
# KUBELOGIN_VERSION. TODO: fill these from the upstream release for KUBELOGIN_VERSION (the
# checksums published with the int128/kubelogin release). They are deliberately empty here: until
# an entry exists, the manual kubelogin install refuses to download that asset (fail closed).
# A different table can be passed to KubectlOIDCSetup(kubelogin_sha256=...).
KUBELOGIN_SHA256: dict = {}


class Colors:
    """ANSI color codes for terminal output."""
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    BLUE = '\033[94m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'
    BOLD = '\033[1m'
    END = '\033[0m'


class KubectlOIDCSetup:
    """Main setup class for kubectl OIDC configuration."""
    
    # Default fallback cluster configuration. TLS is always verified: no insecure-skip-tls-verify.
    # Add 'certificate-authority-data' for the cluster CA here or via the downloaded, verified
    # cluster config if the system trust store does not already trust the API server.
    DEFAULT_CLUSTER_CONFIG = """apiVersion: v1
kind: Config
preferences: {}
current-context: itl
clusters:
  - cluster:
      server: https://10.99.100.4:6443
      tls-server-name: 10.99.100.4
    name: kubernetes
  - cluster:
      server: https://127.0.0.1:16643
      tls-server-name: 10.99.100.4
    name: kubernetes-ssh-tunnel
contexts:
  - context:
      cluster: kubernetes
      user: oidc-user
    name: itl
  - context:
      cluster: kubernetes-ssh-tunnel
      user: oidc-user
    name: itl-ssh-tunnel
  - context:
      cluster: kubernetes
      user: oidc-user-python
    name: itl-python
  - context:
      cluster: kubernetes-ssh-tunnel
      user: oidc-user-python
    name: itl-ssh-tunnel-python
users:
  - name: oidc-user
    user:
      exec:
        apiVersion: client.authentication.k8s.io/v1beta1
        args:
          - oidc-login
          - get-token
          - '--oidc-issuer-url=https://sts.itlusions.com/realms/itlusions'
          - '--oidc-client-id=kubernetes-oidc'
        command: kubectl
        env: null
        interactiveMode: IfAvailable
        provideClusterInfo: false
  - name: oidc-user-python
    user:
      exec:
        apiVersion: client.authentication.k8s.io/v1beta1
        args:
          - -m
          - itl_kubectl_oidc_setup.auth
        command: python
        env: null
        interactiveMode: IfAvailable
        provideClusterInfo: false
"""
    
    def __init__(self, kubelogin_sha256: Optional[dict] = None):
        self.system = platform.system().lower()
        self.arch = platform.machine().lower()
        # Asset file name -> SHA256 for KUBELOGIN_VERSION. Defaults to the module table.
        self.kubelogin_checksums = dict(
            KUBELOGIN_SHA256 if kubelogin_sha256 is None else kubelogin_sha256
        )
        self.home_dir = Path.home()
        self.kubectl_dir = self.home_dir / ".kubectl"
        self.plugins_dir = (
            self.kubectl_dir / "plugins"
            if self.system == "windows"
            else self.home_dir / ".local" / "bin"
        )
        self.kubectl_exe = None  # Will store full path if manually installed
        self.kubeconfig_path = self.home_dir / ".kube" / "config"
        
        # Default cluster config URL - Update this to your API endpoint
        self.default_cluster_config_url = "https://cluster-config-api.itlusions.com/api/v1/cluster-config"
        
        # OIDC Configuration
        self.oidc_config = {
            "issuer_url": "https://sts.itlusions.com/realms/itlusions",
            "client_id": "kubernetes-oidc",
            "extra_scopes": "email,profile",
            "username_claim": "preferred_username",
            "groups_claim": "groups"
        }

    def print_header(self):
        """Print the tool header."""
        print(f"{Colors.GREEN}{Colors.BOLD}")
        print("ITlusions Kubernetes OIDC Setup Tool")
        print("=" * 50)
        print(f"{Colors.END}")
        print(
            f"{Colors.CYAN}Configuring kubectl OIDC authentication for ITlusions "
            f"cluster{Colors.END}"
        )
        print()

    def run_command(self, command, check=True, capture_output=True):
        """Run a shell command and return the result."""
        try:
            if isinstance(command, str):
                command = command.split()
            
            # If we have a manually installed kubectl and command uses kubectl, use full path
            if self.kubectl_exe and command[0] == "kubectl":
                command[0] = self.kubectl_exe
            
            result = subprocess.run(
                command,
                check=check,
                capture_output=capture_output,
                text=True
            )
            return result
        except subprocess.CalledProcessError as e:
            if check:
                print(f"{Colors.RED}FAIL: Command failed: {' '.join(command)}{Colors.END}")
                print(f"{Colors.RED}Error: {e.stderr if e.stderr else str(e)}{Colors.END}")
                return None
            return e
        except FileNotFoundError:
            print(f"{Colors.RED}FAIL: Command not found: {command[0]}{Colors.END}")
            return None

    def check_kubectl(self):
        """Check if kubectl is installed and accessible."""
        print(f"{Colors.YELLOW}Checking kubectl installation...{Colors.END}")
        
        result = self.run_command("kubectl version --client --output=json", check=False)
        if result and result.returncode == 0:
            try:
                version_info = json.loads(result.stdout)
                version = version_info.get("clientVersion", {}).get("gitVersion", "unknown")
                print(f"{Colors.GREEN}OK: kubectl found (version: {version}){Colors.END}")
                return True
            except Exception:
                print(f"{Colors.GREEN}OK: kubectl found{Colors.END}")
                return True
        else:
            print(f"{Colors.RED}FAIL: kubectl not found{Colors.END}")
            return False

    def install_kubectl(self, allow_sudo=False):
        """Install kubectl if not present. sudo is only used when allow_sudo is True."""
        print(f"{Colors.YELLOW}Installing kubectl {KUBECTL_VERSION}...{Colors.END}")

        if self.system == "windows":
            return self._install_kubectl_windows()
        elif self.system == "darwin":
            return self._install_kubectl_macos(allow_sudo)
        elif self.system == "linux":
            return self._install_kubectl_linux(allow_sudo)
        else:
            print(f"{Colors.RED}FAIL: Unsupported operating system: {self.system}{Colors.END}")
            return False

    def _install_kubectl_windows(self):
        """Install kubectl on Windows."""
        try:
            # Try winget first
            result = self.run_command(
                "winget install -e --id Kubernetes.kubectl --silent", check=False
            )
            if result and result.returncode == 0:
                print(f"{Colors.GREEN}OK: kubectl installed via winget{Colors.END}")
                
                # Wait a moment for winget to complete
                import time
                time.sleep(2)
                
                # Refresh PATH by reading from registry
                self._refresh_windows_path()
                
                # Verify installation
                if self.check_kubectl():
                    return True
                else:
                    print(
                        f"{Colors.YELLOW}WARN:winget completed but kubectl not yet in PATH, "
                        f"falling back to manual install{Colors.END}"
                    )
            
            # Fallback to manual download
            print(f"{Colors.YELLOW}⬇Downloading kubectl {KUBECTL_VERSION} manually...{Colors.END}")
            kubectl_path = self.kubectl_dir / "kubectl.exe"

            self.kubectl_dir.mkdir(exist_ok=True)
            self._download_verified_kubectl("windows", "amd64", kubectl_path)
            
            # Add to current session PATH immediately
            kubectl_dir_str = str(self.kubectl_dir)
            current_path = os.environ.get("PATH", "")
            if kubectl_dir_str not in current_path:
                os.environ["PATH"] = f"{kubectl_dir_str};{current_path}"
                print(
                    f"{Colors.GREEN}OK: Added {kubectl_dir_str} to PATH "
                    f"for this session{Colors.END}"
                )
            
            # Add to user PATH permanently
            if self._add_to_user_path_permanently(kubectl_dir_str):
                print(
                    f"{Colors.GREEN}OK: kubectl will be available in all future "
                    f"terminals{Colors.END}"
                )
            else:
                print(
                    f"{Colors.YELLOW}To use kubectl in new terminals, restart them or "
                    f"log off/on{Colors.END}"
                )
            
            # Store kubectl path for use in subsequent commands
            self.kubectl_exe = str(kubectl_path)
            
            print(f"{Colors.GREEN}OK: kubectl downloaded to {kubectl_path}{Colors.END}")
            return True
            
        except Exception as e:
            print(f"{Colors.RED}FAIL: Failed to install kubectl: {e}{Colors.END}")
            return False
    
    def _refresh_windows_path(self):
        """Refresh PATH from Windows registry."""
        try:
            import winreg
            
            # Read user PATH
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_READ) as key:
                user_path, _ = winreg.QueryValueEx(key, 'Path')
            
            # Read system PATH
            env_key_path = r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, env_key_path, 0, winreg.KEY_READ
            ) as key:
                system_path, _ = winreg.QueryValueEx(key, 'Path')
            
            # Update current session PATH
            os.environ["PATH"] = f"{user_path};{system_path}"
            
        except Exception:
            pass  # Silently fail, we have fallback
    
    def _add_to_user_path_permanently(self, directory):
        """Add directory to user PATH permanently via registry."""
        try:
            import winreg
            
            directory = str(directory)
            
            # Open user environment key for reading
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_READ) as key:
                try:
                    current_path, _ = winreg.QueryValueEx(key, 'Path')
                except FileNotFoundError:
                    current_path = ""
            
            # Check if already in PATH
            path_entries = [p.strip() for p in current_path.split(';') if p.strip()]
            if directory in path_entries:
                return True
            
            # Add to PATH
            new_path = f"{current_path};{directory}" if current_path else directory
            
            # Write back to registry
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_WRITE
            ) as key:
                winreg.SetValueEx(key, 'Path', 0, winreg.REG_EXPAND_SZ, new_path)
            
            # Broadcast environment change
            import ctypes
            HWND_BROADCAST = 0xFFFF
            WM_SETTINGCHANGE = 0x1A
            SMTO_ABORTIFHUNG = 0x0002
            result = ctypes.c_long()
            ctypes.windll.user32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment",
                SMTO_ABORTIFHUNG, 5000, ctypes.byref(result)
            )
            
            print(f"{Colors.GREEN}OK: Permanently added {directory} to user PATH{Colors.END}")
            return True
            
        except Exception as e:
            print(f"{Colors.YELLOW}WARN:Could not update PATH permanently: {e}{Colors.END}")
            return False

    def _install_kubectl_macos(self, allow_sudo=False):
        """Install kubectl on macOS."""
        try:
            # Try homebrew first
            result = self.run_command("brew install kubectl", check=False)
            if result and result.returncode == 0:
                print(f"{Colors.GREEN}OK: kubectl installed via homebrew{Colors.END}")
                return True

            # Fallback to manual download
            return self._install_kubectl_unix("darwin", "amd64", allow_sudo)

        except Exception as e:
            print(f"{Colors.RED}FAIL: Failed to install kubectl: {e}{Colors.END}")
            return False

    def _install_kubectl_linux(self, allow_sudo=False):
        """Install kubectl on Linux."""
        try:
            # Determine architecture
            arch_map = {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "arm"}
            arch = arch_map.get(self.arch, "amd64")

            return self._install_kubectl_unix("linux", arch, allow_sudo)

        except Exception as e:
            print(f"{Colors.RED}FAIL: Failed to install kubectl: {e}{Colors.END}")
            return False

    def _download_verified_kubectl(self, os_name, arch, dest_path):
        """Download the pinned kubectl for os_name/arch to dest_path after verifying its SHA256
        against the published checksum file for that exact version and platform. On any
        mismatch or non-https URL the partial download is deleted and IntegrityError is raised.
        The destination is only written once the digest matches."""
        binary_name = "kubectl.exe" if os_name == "windows" else "kubectl"
        base_url = (
            f"https://dl.k8s.io/release/{KUBECTL_VERSION}/bin/{os_name}/{arch}/{binary_name}"
        )
        require_https(base_url)

        with urllib.request.urlopen(base_url + ".sha256", timeout=30) as response:
            checksum_text = response.read().decode("utf-8", errors="strict")
        expected = parse_published_sha256(checksum_text)

        dest_path = Path(dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(base_url, timeout=120) as response, \
                    open(dest_path, "wb") as handle:
                shutil.copyfileobj(response, handle)
            verify_sha256(
                sha256_file(dest_path), expected,
                f"kubectl {KUBECTL_VERSION} ({os_name}/{arch})",
            )
        except Exception:
            dest_path.unlink(missing_ok=True)
            raise
        print(f"{Colors.GREEN}OK: SHA256 verified for kubectl {KUBECTL_VERSION}{Colors.END}")
        if os_name != "windows":
            dest_path.chmod(0o755)
        return dest_path

    def _install_kubectl_unix(self, os_name, arch, allow_sudo=False):
        """Install kubectl on Unix-like systems.

        Install order: a user-writable directory already on PATH (~/.local/bin or ~/bin), then
        /usr/local/bin if the current user can write to it. Only if neither is possible, and
        allow_sudo is True, is /usr/local/bin written with sudo. Without allow_sudo, sudo is
        never run; the binary goes to ~/.local/bin and the user is told how to move it.
        """
        home_bin = self.home_dir / ".local" / "bin"
        path_entries = {
            os.path.normcase(os.path.realpath(p))
            for p in os.environ.get("PATH", "").split(os.pathsep) if p
        }
        user_dirs = [self.home_dir / "bin", home_bin]
        on_path = [
            d for d in user_dirs
            if os.path.normcase(os.path.realpath(str(d))) in path_entries
        ]
        system_bin = Path("/usr/local/bin")

        use_sudo = False
        if on_path:
            target_dir = on_path[0]
        elif system_bin.is_dir() and os.access(system_bin, os.W_OK):
            target_dir = system_bin
        elif allow_sudo:
            target_dir = system_bin
            use_sudo = True
        else:
            target_dir = home_bin
            print(
                f"{Colors.YELLOW}WARN:{system_bin} is not writable and sudo was not allowed; "
                f"installing to {home_bin} instead. Re-run with --allow-sudo to install to "
                f"{system_bin}.{Colors.END}"
            )

        target_path = target_dir / "kubectl"
        if use_sudo:
            print(
                f"{Colors.YELLOW}Installing to {target_path} requires sudo "
                f"(enabled by --allow-sudo).{Colors.END}"
            )

        work_dir = Path(tempfile.mkdtemp(prefix="itlc-kubectl-"))
        try:
            print(f"{Colors.YELLOW}⬇Downloading kubectl {KUBECTL_VERSION}...{Colors.END}")
            staged = self._download_verified_kubectl(os_name, arch, work_dir / "kubectl")
            if use_sudo:
                subprocess.run(
                    ["sudo", "install", "-m", "0755", str(staged), str(target_path)],
                    check=True,
                )
            else:
                target_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(staged), str(target_path))
                target_path.chmod(0o755)
        except IntegrityError as exc:
            print(f"{Colors.RED}FAIL: Refusing to install kubectl: {exc}{Colors.END}")
            return False
        except subprocess.CalledProcessError as exc:
            print(f"{Colors.RED}FAIL: sudo install to {target_path} failed: {exc}{Colors.END}")
            return False
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

        print(f"{Colors.GREEN}OK: kubectl {KUBECTL_VERSION} installed to {target_path}{Colors.END}")
        if target_dir not in on_path:
            print(
                f"{Colors.YELLOW}WARN:Add {target_dir} to your PATH if not already there"
                f"{Colors.END}"
            )
        return True

    def check_kubelogin(self):
        """Check if kubelogin plugin is installed."""
        print(f"{Colors.YELLOW}Checking kubelogin plugin...{Colors.END}")
        
        result = self.run_command("kubectl plugin list", check=False)
        if result and result.returncode == 0 and "oidc-login" in result.stdout:
            print(f"{Colors.GREEN}OK: kubelogin plugin found{Colors.END}")
            return True
        else:
            print(f"{Colors.YELLOW}WARN:kubelogin plugin not found{Colors.END}")
            return False

    def install_kubelogin(self):
        """Install kubelogin plugin."""
        print(f"{Colors.YELLOW}Installing kubelogin plugin...{Colors.END}")
        
        # Try krew first
        result = self.run_command("kubectl krew install oidc-login", check=False)
        if result and result.returncode == 0:
            print(f"{Colors.GREEN}OK: kubelogin installed via krew{Colors.END}")
            return True
        
        # Manual installation
        return self._install_kubelogin_manual()

    def _install_kubelogin_manual(self):
        """Manually install kubelogin."""
        print(f"{Colors.YELLOW}⬇Downloading kubelogin manually...{Colors.END}")
        
        try:
            version = KUBELOGIN_VERSION
            
            if self.system == "windows":
                url = f"https://github.com/int128/kubelogin/releases/download/{version}/kubelogin_windows_amd64.zip"
                installed = self._download_and_extract_zip(
                    url, "kubelogin.exe", "kubectl-oidc_login.exe"
                )
                if installed:
                    self._add_plugins_dir_to_path()
                return installed
            elif self.system == "darwin":
                # macOS uses arm64 for Apple Silicon, amd64 for Intel
                arch = "arm64" if self.arch in ["arm64", "aarch64"] else "amd64"
                url = f"https://github.com/int128/kubelogin/releases/download/{version}/kubelogin_darwin_{arch}.zip"
                return self._download_and_extract_zip(url, "kubelogin", "kubectl-oidc_login")
            elif self.system == "linux":
                if self.arch in ["arm64", "aarch64"]:
                    arch = "arm64"
                elif self.arch.startswith("arm"):
                    arch = "arm"
                else:
                    arch = "amd64"
                url = f"https://github.com/int128/kubelogin/releases/download/{version}/kubelogin_linux_{arch}.zip"
                return self._download_and_extract_zip(url, "kubelogin", "kubectl-oidc_login")
            
        except Exception as e:
            print(f"{Colors.RED}FAIL: Failed to install kubelogin: {e}{Colors.END}")
            return False

    def _add_plugins_dir_to_path(self):
        """Make the kubectl plugin directory discoverable on Windows."""
        plugins_dir_str = str(self.plugins_dir)
        current_path = os.environ.get("PATH", "")
        if plugins_dir_str not in current_path.split(";"):
            os.environ["PATH"] = f"{plugins_dir_str};{current_path}"
        self._add_to_user_path_permanently(plugins_dir_str)

    @contextmanager
    def _verified_kubelogin_archive(self, url) -> Iterator[Path]:
        """Download a kubelogin release asset to a private temp dir and yield its path once its
        SHA256 matches the digest pinned for that asset name.

        Fails closed before anything is extracted: a non-https URL, an asset with no pinned digest
        (the table is still empty for most assets), or a digest mismatch raises IntegrityError. The
        temp dir is removed on exit, whether or not the install succeeds.
        """
        require_https(url)
        asset_name = url.rsplit("/", 1)[-1]
        pinned = self.kubelogin_checksums.get(asset_name)
        if not pinned:
            raise IntegrityError(
                f"no pinned SHA256 for {asset_name} ({KUBELOGIN_VERSION}); refusing to install "
                "kubelogin without a verified checksum"
            )
        expected = normalize_sha256(pinned)

        download_dir = Path(tempfile.mkdtemp(prefix="itlc-kubelogin-"))
        try:
            archive_path = download_dir / asset_name
            with urllib.request.urlopen(url, timeout=120) as response, \
                    open(archive_path, "wb") as handle:
                shutil.copyfileobj(response, handle)
            verify_sha256(sha256_file(archive_path), expected,
                          f"{asset_name} ({KUBELOGIN_VERSION})")
            print(f"{Colors.GREEN}OK: SHA256 verified for {asset_name}{Colors.END}")
            yield archive_path
        finally:
            shutil.rmtree(download_dir, ignore_errors=True)

    def _finish_kubelogin_install(self, source_name, target_name):
        """Rename the extracted kubelogin binary to its kubectl plugin name."""
        source_path = self.plugins_dir / source_name
        target_path = self.plugins_dir / target_name

        if source_path.exists():
            source_path.rename(target_path)
            target_path.chmod(0o755)
            print(f"{Colors.GREEN}OK: kubelogin installed to {target_path}{Colors.END}")
            return True
        return False

    def _download_and_extract_zip(self, url, source_name, target_name):
        """Download (checksum-verified), extract and install a kubelogin ZIP archive."""
        self.plugins_dir.mkdir(parents=True, exist_ok=True)

        with self._verified_kubelogin_archive(url) as archive_path:
            with zipfile.ZipFile(archive_path, 'r') as zip_file:
                zip_file.extract(source_name, self.plugins_dir)
        return self._finish_kubelogin_install(source_name, target_name)

    def _download_and_extract_tar(self, url, source_name, target_name):
        """Download (checksum-verified), extract and install a kubelogin TAR.GZ archive."""
        self.plugins_dir.mkdir(parents=True, exist_ok=True)

        with self._verified_kubelogin_archive(url) as archive_path:
            with tarfile.open(archive_path, 'r:gz') as tar_file:
                tar_file.extract(source_name, self.plugins_dir)
        return self._finish_kubelogin_install(source_name, target_name)

    def configure_oidc(self, cluster_context=None):
        """Configure kubectl with OIDC authentication."""
        print(f"{Colors.YELLOW}Configuring OIDC authentication...{Colors.END}")
        
        if not cluster_context:
            result = self.run_command("kubectl config current-context", check=False)
            if result and result.returncode == 0:
                cluster_context = result.stdout.strip()
                print(
                    f"{Colors.BLUE}Using current cluster context: "
                    f"{cluster_context}{Colors.END}"
                )
            else:
                print(
                    f"{Colors.RED}FAIL: No kubectl context found. "
                    f"Please configure kubectl first.{Colors.END}"
                )
                return False
        
        # Configure OIDC user
        oidc_args = [
            "kubectl", "config", "set-credentials", "oidc-user",
            "--exec-api-version=client.authentication.k8s.io/v1beta1",
            "--exec-command=kubectl",
            "--exec-arg=oidc-login",
            "--exec-arg=get-token",
            f"--exec-arg=--oidc-issuer-url={self.oidc_config['issuer_url']}",
            f"--exec-arg=--oidc-client-id={self.oidc_config['client_id']}",
            *[
                f"--exec-arg=--oidc-extra-scope={scope}"
                for scope in self.oidc_config['extra_scopes'].split(',')
            ]
        ]
        
        result = self.run_command(oidc_args, capture_output=False)
        if not result or result.returncode != 0:
            print(f"{Colors.RED}FAIL: Failed to configure OIDC user{Colors.END}")
            return False
        
        print(f"{Colors.GREEN}OK: OIDC user credentials configured{Colors.END}")
        
        # Create OIDC context
        context_args = [
            "kubectl", "config", "set-context", "oidc-context",
            f"--cluster={cluster_context}",
            "--user=oidc-user"
        ]
        
        result = self.run_command(context_args, capture_output=False)
        if not result or result.returncode != 0:
            print(f"{Colors.RED}FAIL: Failed to create OIDC context{Colors.END}")
            return False
        
        print(f"{Colors.GREEN}OK: OIDC context created{Colors.END}")
        return True

    def test_authentication(self):
        """Test OIDC authentication."""
        print(f"{Colors.YELLOW}Testing OIDC authentication...{Colors.END}")
        
        # Switch to OIDC context
        result = self.run_command("kubectl config use-context oidc-context", capture_output=False)
        if not result or result.returncode != 0:
            print(f"{Colors.RED}FAIL: Failed to switch to OIDC context{Colors.END}")
            return False
        
        print(f"{Colors.GREEN}OK: Switched to OIDC context{Colors.END}")
        print()
        print(f"{Colors.CYAN}Authentication is ready!{Colors.END}")
        print()
        print(f"{Colors.BOLD}Next steps:{Colors.END}")
        print(f"   1. Run: {Colors.WHITE}kubectl get pods{Colors.END}")
        print("   2. Browser will open for Keycloak login")
        print("   3. Choose your authentication method:")
        print(f"      • {Colors.CYAN}EntraID - ITlusions{Colors.END} (Azure AD SSO)")
        print(f"      • {Colors.CYAN}Github - ITlusions{Colors.END} (GitHub SSO)")
        print("      • Direct username/password")
        print()
        print(f"{Colors.YELLOW}Keycloak Admin Console: https://sts.itlusions.com/admin{Colors.END}")
        
        return True

    def download_cluster_config(self, config_url=None, use_fallback=True, expected_sha256=None):
        """Download cluster configuration from URL and merge with kubeconfig.

        The download is refused unless the URL is https AND expected_sha256 (the SHA256 of the
        cluster config file, supplied out of band by the operator) matches the downloaded bytes.
        With use_fallback, the embedded DEFAULT_CLUSTER_CONFIG (which is part of this package and
        verifies TLS) is used instead of a refused download.
        """
        if not config_url:
            config_url = self.default_cluster_config_url

        print(f"{Colors.YELLOW}Downloading cluster configuration...{Colors.END}")
        print(f"{Colors.BLUE}   URL: {config_url}{Colors.END}")

        cluster_config = None

        try:
            require_https(config_url)
            if not expected_sha256:
                raise IntegrityError(
                    "no expected SHA256 for the cluster config - refusing to apply an unverified "
                    "download. Pass --cluster-config-sha256 with the published digest."
                )

            import requests

            response = requests.get(config_url, timeout=10)
            response.raise_for_status()
            require_https(response.url)  # a redirect to plain http is refused too
            verify_sha256(
                sha256_bytes(response.content), expected_sha256, "cluster configuration"
            )

            cluster_config = response.text
            print(f"{Colors.GREEN}OK: Downloaded cluster configuration from API{Colors.END}")
            
            # Create .kube directory if it doesn't exist
            self.kubeconfig_path.parent.mkdir(parents=True, exist_ok=True)
            
            # If kubeconfig exists, backup first
            if self.kubeconfig_path.exists():
                backup_path = self.kubeconfig_path.with_suffix('.config.backup')
                shutil.copy2(self.kubeconfig_path, backup_path)
                print(
                    f"{Colors.GREEN}OK: Backed up existing kubeconfig to {backup_path}{Colors.END}"
                )
                
                # Merge configurations using kubectl
                with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as tmp:
                    tmp.write(cluster_config)
                    tmp_path = tmp.name
                
                env = os.environ.copy()
                env['KUBECONFIG'] = f"{self.kubeconfig_path}{os.pathsep}{tmp_path}"
                
                result = subprocess.run(
                    [self.kubectl_exe or 'kubectl', 'config', 'view', '--flatten'],
                    env=env,
                    capture_output=True,
                    text=True
                )
                
                if result.returncode == 0:
                    self.kubeconfig_path.write_text(result.stdout)
                    os.unlink(tmp_path)
                    print(
                        f"{Colors.GREEN}OK: Merged cluster config with existing "
                        f"kubeconfig{Colors.END}"
                    )
                else:
                    os.unlink(tmp_path)
                    raise Exception(f"Failed to merge configs: {result.stderr}")
            else:
                # No existing config, just write it
                self.kubeconfig_path.write_text(cluster_config)
                print(
                    f"{Colors.GREEN}OK: Cluster configuration saved to "
                    f"{self.kubeconfig_path}{Colors.END}"
                )
            
            # Get cluster name from config
            result = self.run_command("kubectl config get-contexts -o name", check=False)
            if result and result.returncode == 0:
                contexts = result.stdout.strip().split('\n')
                if contexts:
                    print(f"{Colors.GREEN}OK: Available contexts:{Colors.END}")
                    for ctx in contexts:
                        print(f"   • {ctx}")
            
            return True
            
        except ImportError:
            print(f"{Colors.YELLOW}WARN:requests library not available{Colors.END}")
            if use_fallback:
                print(f"{Colors.CYAN}Using embedded default configuration...{Colors.END}")
                cluster_config = self.DEFAULT_CLUSTER_CONFIG
            else:
                return False
        except Exception as e:
            print(f"{Colors.YELLOW}WARN:Failed to download cluster config: {e}{Colors.END}")
            if use_fallback:
                print(f"{Colors.CYAN}Using embedded default configuration...{Colors.END}")
                cluster_config = self.DEFAULT_CLUSTER_CONFIG
            else:
                print(
                    f"{Colors.YELLOW}Please check the URL or contact your "
                    f"cluster administrator{Colors.END}"
                )
                return False
        
        # Apply cluster config (either downloaded or fallback)
        if not cluster_config:
            return False
            
        try:
            # Create .kube directory if it doesn't exist
            self.kubeconfig_path.parent.mkdir(parents=True, exist_ok=True)
            
            # If kubeconfig exists, backup first
            if self.kubeconfig_path.exists():
                backup_path = self.kubeconfig_path.with_suffix('.config.backup')
                shutil.copy2(self.kubeconfig_path, backup_path)
                print(
                    f"{Colors.GREEN}OK: Backed up existing kubeconfig to {backup_path}{Colors.END}"
                )
                
                # Merge configurations using kubectl
                with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as tmp:
                    tmp.write(cluster_config)
                    tmp_path = tmp.name
                
                env = os.environ.copy()
                env['KUBECONFIG'] = f"{self.kubeconfig_path}{os.pathsep}{tmp_path}"
                
                result = subprocess.run(
                    [self.kubectl_exe or 'kubectl', 'config', 'view', '--flatten'],
                    env=env,
                    capture_output=True,
                    text=True
                )
                
                if result.returncode == 0:
                    self.kubeconfig_path.write_text(result.stdout)
                    os.unlink(tmp_path)
                    print(
                        f"{Colors.GREEN}OK: Merged cluster config with existing "
                        f"kubeconfig{Colors.END}"
                    )
                else:
                    os.unlink(tmp_path)
                    raise Exception(f"Failed to merge configs: {result.stderr}")
            else:
                # No existing config, just write it
                self.kubeconfig_path.write_text(cluster_config)
                print(
                    f"{Colors.GREEN}OK: Cluster configuration saved to "
                    f"{self.kubeconfig_path}{Colors.END}"
                )
            
            # Get cluster name from config
            result = self.run_command("kubectl config get-contexts -o name", check=False)
            if result and result.returncode == 0:
                contexts = result.stdout.strip().split('\n')
                if contexts:
                    print(f"{Colors.GREEN}OK: Available contexts:{Colors.END}")
                    for ctx in contexts:
                        print(f"   • {ctx}")
            
            return True
        except Exception as e:
            print(f"{Colors.RED}FAIL: Failed to apply cluster config: {e}{Colors.END}")
            return False

    def run_setup(
        self, cluster_context=None, test_auth=True, download_config=False,
        config_url=None, python_only=False, cluster_config_sha256=None, allow_sudo=False,
    ):
        """Run the complete setup process.

        cluster_config_sha256: published SHA256 of the cluster config; required to apply a
            downloaded config (otherwise the embedded fallback is used).
        allow_sudo: permit sudo to install kubectl into /usr/local/bin when no user-writable
            PATH directory is available. Off by default; sudo is never run silently.
        """
        self.print_header()
        
        if python_only:
            print(
                f"{Colors.CYAN}Python-only mode: Skipping kubelogin binary "
                f"installation{Colors.END}"
            )
        
        # Check and install kubectl
        if not self.check_kubectl():
            if not self.install_kubectl(allow_sudo=allow_sudo):
                print(f"{Colors.RED}FAIL: Setup failed: Could not install kubectl{Colors.END}")
                return False
            
            # Verify kubectl is now accessible
            print(f"{Colors.YELLOW}Verifying kubectl installation...{Colors.END}")
            if not self.check_kubectl():
                # Try using full path if available
                if self.kubectl_exe:
                    print(f"{Colors.YELLOW}Using kubectl from: {self.kubectl_exe}{Colors.END}")
                else:
                    print(
                        f"{Colors.RED}FAIL: kubectl installed but not accessible. "
                        f"Please restart your terminal.{Colors.END}"
                    )
                    return False
        
        # Check and install kubelogin (skip if python_only)
        if not python_only:
            if not self.check_kubelogin():
                if not self.install_kubelogin():
                    print(
                        f"{Colors.YELLOW}WARN:kubelogin plugin installation failed, "
                        f"but you can continue{Colors.END}"
                    )
                    print(f"{Colors.YELLOW}   Manual installation: https://github.com/int128/kubelogin{Colors.END}")
        else:
            print(f"{Colors.CYAN}⏭ Skipping kubelogin binary check{Colors.END}")
        
        # Download cluster config if requested or if no context found
        if download_config or config_url:
            if not self.download_cluster_config(
                config_url, expected_sha256=cluster_config_sha256
            ):
                print(
                    f"{Colors.RED}FAIL: Setup failed: Could not download cluster config"
                    f"{Colors.END}"
                )
                return False
        
        # Configure OIDC
        if not self.configure_oidc(cluster_context):
            print(f"{Colors.RED}FAIL: Setup failed: Could not configure OIDC{Colors.END}")
            return False
        
        # Test authentication
        if test_auth:
            if not self.test_authentication():
                print(
                    f"{Colors.RED}FAIL: Setup completed but authentication test failed"
                    f"{Colors.END}"
                )
                return False
        
        print()
        print(f"{Colors.GREEN}{Colors.BOLD}Setup completed successfully! {Colors.END}")
        return True
