{
  description = "follow-nix - flake follows checker";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-parts.url = "github:hercules-ci/flake-parts";
    treefmt-nix = {
      url = "github:numtide/treefmt-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    git-hooks-nix = {
      url = "github:cachix/git-hooks.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    inputs:
    inputs.flake-parts.lib.mkFlake { inherit inputs; } {
      imports = [
        inputs.treefmt-nix.flakeModule
        inputs.git-hooks-nix.flakeModule
      ];

      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];

      perSystem = { config, pkgs, ... }: {
        treefmt = {
          programs = {
            nixpkgs-fmt.enable = true;
            ruff-check.enable = true;
            ruff-format.enable = true;
            deadnix.enable = true;
            statix.enable = true;
          };
        };

        pre-commit.settings = {
          hooks = {
            treefmt.enable = true;
          };
        };

        packages = rec {
          follow-nix = pkgs.stdenvNoCC.mkDerivation {
            pname = "follow-nix";
            version = "0.1.0";
            src = ./.;
            nativeBuildInputs = [ pkgs.python3 ];
            buildPhase = ''
              python3 -m py_compile src/follow_nix.py
            '';
            installPhase = ''
              install -Dm755 src/follow_nix.py $out/bin/follow-nix
              patchShebangs $out/bin/follow-nix
            '';
            meta = {
              description = "Report flake inputs that could follow a root input, and follows that override upstream pins";
              mainProgram = "follow-nix";
            };
          };
          default = follow-nix;
        };

        devShells.default = pkgs.mkShell {
          nativeBuildInputs = with pkgs; [
            python3
            ruff
          ];
          shellHook = config.pre-commit.installationScript;
        };
      };

      flake = {
        overlays = rec {
          follow-nix = _final: prev: {
            follow-nix = inputs.self.packages.${prev.stdenv.hostPlatform.system}.follow-nix;
          };
          default = follow-nix;
        };
      };
    };
}
