{
  description = "Umseitig development shell";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { nixpkgs, ... }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      # Playwright only finds browsers of its own revision: fails when nixpkgs and frontend/package.json differ
      checks = forAllSystems (pkgs: {
        playwright-version =
          let
            want = (builtins.fromJSON (builtins.readFile ./frontend/package.json)).devDependencies."@playwright/test";
            have = pkgs.playwright-driver.version;
          in
          pkgs.runCommand "playwright-version" { } ''
            [ "${want}" = "${have}" ] || { echo "@playwright/test ${want} != nixpkgs playwright-driver ${have}: run nix flake update"; exit 1; }
            touch $out
          '';
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = with pkgs; [
            python314
            uv
            nodejs_24
            pnpm_10
            exiftool
            postgresql
            actionlint
            shellcheck
            trivy
            kubernetes-helm
            kubeconform
            kind
            kubectl
            jq
          ];

          # native libs for prebuilt Python wheels
          LD_LIBRARY_PATH = pkgs.lib.makeLibraryPath [
            pkgs.stdenv.cc.cc.lib
            pkgs.zlib
          ];

          UV_PYTHON = "${pkgs.python314}/bin/python3.14";
          UV_PYTHON_DOWNLOADS = "never";
          UV_PYTHON_PREFERENCE = "only-system";

          PLAYWRIGHT_BROWSERS_PATH = pkgs.playwright-driver.browsers.override {
            withFirefox = false;
            withWebkit = false;
          };
          PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS = "true";

          # uv would warn that an outer venv does not match backend/.venv
          shellHook = "unset VIRTUAL_ENV";
        };
      });
    };
}
