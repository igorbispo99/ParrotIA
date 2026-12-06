cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.6.0"
  sha256 arm:   "c2a0bb45354e01da755f58b10f4d2d29602c61d91f489183e001f4b244a240ed",
         intel: "e622ac620c35943d0619dc603c81cd3dd3625bac58a64de8326f027949825e52"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
