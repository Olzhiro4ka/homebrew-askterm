class Askterm < Formula
  desc "Local Git and terminal assistant for Apple Silicon powered by llm.asm"
  homepage "https://github.com/Olzhiro4ka/homebrew-askterm"
  url "https://github.com/Olzhiro4ka/homebrew-askterm.git",
      tag:      "v0.1.2",
      revision: "a955ae92c209a57a265c2dd4e74d0c25b7d098b8"
  license "MIT"

  head do
    url "https://github.com/Olzhiro4ka/homebrew-askterm.git", branch: "main"

    resource "llm-workers" do
      url "https://codeload.github.com/Olzhiro4ka/llm.asm/tar.gz/e86dcc830416e26d141da9103433f18d6ab8e68b"
      sha256 "2f27c19e9b7b5ea34d9a288524b896d983f786b9783f3a08e3362e08be5c3791"
    end

    resource "llm-text" do
      url "https://codeload.github.com/Olzhiro4ka/llm.asm/tar.gz/79c1ca4dc0e28c6888e89ae18e8ae51ac51e2b31"
      sha256 "645ec126fea63c2281530304b3f2d7853f1a831a3aab24191e66c3d87fb61541"
    end
  end

  bottle do
    root_url "https://github.com/Olzhiro4ka/homebrew-askterm/releases/download/v0.1.2"
    sha256 cellar: :any, arm64_tahoe:   "8ec73652663a96de180043545dfafc6302758e64f2e2a94165c57c109f5bc226"
    sha256 cellar: :any, arm64_sequoia: "94151e4bea88662c3de283e40a9d1fa448e35fdab39a9c394f327a07b03b7ae0"
  end

  depends_on :macos
  depends_on arch: :arm64
  depends_on "numpy"
  depends_on "python@3.14"

  resource "llm.asm" do
    url "https://codeload.github.com/alesha-pro/llm.asm/tar.gz/db1c05124aa4dfb250560f8518cd8adb46e703fe"
    sha256 "5b7724f609a36c6541ab469eeefb661dda73383c14d65e94466aaef47bde038b"
  end

  def install
    libexec.install "askterm.py", "engine.py", "setup_model.py", "session.py", "api.py", "LICENSE.llm.asm"
    source = buildpath
    if head?
      libexec.install "common.py", "git_context.py", "git_plan.py", "shell_tools.py", "doctor.py"
      zsh_completion.install "completions/_askterm"
      resource("llm-workers").stage do
        workers = Pathname.pwd
        resource("llm-text").stage do
          system "sh", source/"build-engine.sh", workers, Pathname.pwd, libexec
        end
      end
    else
      # The stable tag ships its own single-argument build-session.sh.
      resource("llm.asm").stage do
        phase = "01-qwen3-inference/arm64"
        system "make", "-C", phase, "-f", "Makefile.macos", "DOTPROD=1"
        cp source/"bridge.S", "."
        system "sh", source/"build-session.sh", phase
        libexec.install "#{phase}/build/macos/dotprod/asm-llm"
        libexec.install "#{phase}/build/macos/dotprod/libaskterm.dylib"
        libexec.install "scripts/export_weights.py", "scripts/atomic_output.py"
      end
    end
    python = Formula["python@3.14"].opt_bin/"python3.14"
    bin.mkpath
    (bin/"askterm").write <<~SH
      #!/bin/sh
      exec "#{python}" -EsB "#{libexec}/askterm.py" "$@"
    SH
    (bin/"askterm").chmod 0755
  end

  test do
    if head?
      system "git", "init", "-q"
      assert_match '"version": 1', shell_output("#{bin}/askterm context --json")
      assert_match "0.6B", shell_output("#{bin}/askterm models list")
      assert_predicate zsh_completion/"_askterm", :exist?
      %w[prefill q4].each do |variant|
        assert_predicate libexec/"libaskterm-#{variant}.dylib", :exist?
        assert_match "usage:", shell_output("#{libexec}/asm-llm-#{variant} 2>&1", 2)
      end
    else
      assert_equal "askterm #{version}", shell_output("#{bin}/askterm --version").strip
    end
    assert_equal "$ git status --short --branch", shell_output("#{bin}/askterm status").strip
    assert_match "Engine ok", shell_output("#{bin}/askterm doctor")
    assert_predicate libexec/"libaskterm.dylib", :exist?
    assert_match "usage:", shell_output("#{libexec}/asm-llm 2>&1", 2)
  end
end
