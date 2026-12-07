cask "parrotia" do
  arch arm: "arm64", intel: "x86_64"

  version "1.6.1"
  sha256 arm:   "4d679be86bb59493f75c4b8a577a3b0923058fa8b91ac338970b3b013c861208",
         intel: "9fe19b36f2570b163fb4beb8958953475b128afd3167ac05ed9c4273c0f299c2"

  url "https://github.com/igorbispo99/ParrotIA/releases/download/v#{version}/ParrotIA-#{version}-macos-#{arch}.dmg"
  name "ParrotIA"
  desc "Local audio and video transcription with Whisper"
  homepage "https://github.com/igorbispo99/ParrotIA"

  depends_on macos: :sonoma

  app "ParrotIA.app"
end
