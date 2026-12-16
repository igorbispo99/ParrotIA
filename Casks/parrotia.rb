cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.7.0"
  sha256 arm:   "497157e40bacc1bab291fd5ebf02c6a36ab9197344f7bfa506fc6b38159c6c07",
         intel: "1a8da5d850650af94fa22bc3874db2a38f32ee22b42eb3357784bf59f04eb7a7"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
