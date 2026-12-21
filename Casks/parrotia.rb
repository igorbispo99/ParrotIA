cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.7.3"
  sha256 arm:   "c65e0c3e6a747a00e7251679c58ff5a888272807dea1d52d7a63804614f2d929",
         intel: "3e26cda1c6499607fd8463e49b2f4d188d61dfeaa905175f505c6b21a0dc1541"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
