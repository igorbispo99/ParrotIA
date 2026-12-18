cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.7.2"
  sha256 arm:   "feb725703e0bb62fe1d02fc682ec8c120aaa31233d3539dc6823c6be67c52fa6",
         intel: "cd1ac2e539375d772495b7bcc0228ccb5f218bef99b3dbd4533698ea8a81b0d6"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
