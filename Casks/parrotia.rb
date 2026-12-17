cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.7.1"
  sha256 arm:   "2e8dde3e22c8ffbde9e173398a393959767e7c7ec6ba5fd30ffd19b32a2bdd14",
         intel: "4407b8451be0d3c75c4a901f7ebfc8a2b5aa9cd8ddad66d6dfb4e4dcd9a968e8"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
