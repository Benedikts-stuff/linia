# Vorregistrierung Liniennetz Phase 0

- attachments_sha256: record=8927c32079cab04d0ea487e5d28293ad8a33891c0cd3a70f5113de4800319518
- engine_config_sha256: 98268e9ff20d7951d8cc4a1e4e43690499d03fd171853ec3be94c5c3727b6bed
- engine_error_outages: 3
- git_commit: 06a4d8cf0cccc227ac77559151d84c62802cb0ed
- graph_resolver: jedi
- model_sha256: Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-trunk40.gguf=9d64929a3823271cf857eeae5e2e237c706dbbdb3fa5d976af8540be27d0a23b, Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf=419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4, dflash2-q4_0-sel4.pack=5998c27230a728413d0011a3f9522ea9f856b1ccd8d7f078c4a3335b62ff008b, draft_vocab.bin=b1e1d3a7a9e4bf862dcd5923ce661fb59bbd07907e594df5cf86a62ac235cb91, expert-profile-40x256.bin=b4b6390adf9b89a3f81683632b1d36ad6cce1390d49ba7457a95f330b024ee36, qwen4-gsq-iq3xxs=8f3e0f1829786490bf745cc89b0652d2e9a515e804d3ba3229b528d0c09986c3
- primary: all
- prompt_sha256: 626b93d5b9a3008398ad3d5a3545dcac64865c2c8088420afa9eaa60badec6e6
- reasoning_effort: off
- reserve_a_fixes_sha256: d65878e94c4ddaf0dbb09cf3ba326cdd542d34ccd707c8314538d87c7083c51f
- reserve_a_graphs_sha256: 42fecfb5e4c7b028532fba53c37b3c5a20412daf66c3e88ed31a9d9039458194
- reserve_a_labels_sha256: 7879fd5c1fbb09ffa1aeb0095fdac4bc2c4342d2dc49e797c4ea7879b0abc594
- reserve_a_maps_K1_sha256: fe8e91509df002bf23262f9c684b51b51198708ef16d53deb3e7f05bc2038e31
- reserve_a_maps_K3_sha256: d5054e43ccfb27d0cc7494f0b4265dc4335027a6a69ed34f3e5c758f8d277124
- reserve_a_maps_K4_sha256: 8eaad87018a6de039881f8127fa059cfd0552fb1443dc5a1cc99a91966fe3eca
- reserve_a_maps_K4s_sha256: c4a11d8fca597b410463b3c64a5b9763d83da0b658e8b8f4c93280257dc51da6
- reserve_a_sha256: 93522f71f1e50eddda3f13abf5feb2841d29479e54c8747e4159cab31f83cb4a
- reserve_b_fixes_sha256: e414c54cce616fc91b0659e4c52855114ade2723422d185f0637f08b8c165cf3
- reserve_b_graphs_sha256: 99ac9ce0085e15db75b854d417fcbe44e835edc031eb98b90639bd0c96b6cd6f
- reserve_b_labels_sha256: e452d02dcf9273b74ac58889b410589e5772365765e4924a77367eeb8431f3f4
- reserve_b_sha256: 17c7ac2852028186187de57c8fa9ec7d187611601107e3a9bd2086a844b80fb8
- ripgrep_version: ripgrep 15.1.0
- server_cmd: rig/start-strata.sh (Strata a72b5ff)
- server_model_path: /home/benedikt/strata-packs/trunk/Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-trunk40.gguf
- server_version: Strata 0.1.75.2
- swe_gym_revision: bb94ed9e39bbeb96a7fcbfb533b80f25a7fd59cb
- test_fixes_sha256: a777ad0ffb91813e3ac5efeecf295e4101a4132c28f929a77da533b35d1506d9
- test_graphs_sha256: aff451e9b66cedda7bc8b966f2ef55df3b21f29fcbfb867f0a028702bc625e1a
- test_labels_sha256: 1181ec1d3e3f45168467f6ef4a5a208eacd9b54917767fb9414f19c7421adb22
- test_maps_K1_sha256: 0297e3fe841a510d34bff2ef11672001caf3fdeb1b541a95da593296370b68d0
- test_maps_K3_sha256: 5e64d7cb884f390773317d04682255edb3c0328674969031b653fe9e4a68935a
- test_maps_K4_sha256: 0c9e54722ef9a4bacbb61555249c380642cb9099f6eeca3d2e1fdee72d0afa48
- test_maps_K4s_sha256: 153e9a190de70b03c3aa389d9d7bf38e08d062e32f025d6d0506d9d9866a36a9
- test_sha256: 2592e413308d98b6680e3887af3f547d1f5cb0c702ad852c39f104d440dca89f
- token_counter: server http://localhost:8080/v1/messages/count_tokens
- tool_protocol: native
- workers: 1

## Entscheidungsregel G0

Primärmetrik ist Acc@5 auf Funktionsebene. Δ ist K4 − K1 in Prozentpunkten auf denselben Aufgaben, mit gepaartem 90-%-Bootstrap-Intervall.

- weiter: Δ ≥ 7.5, Intervall über 0 und K4 vor K3.
- weiter-angepasst: 4.5 ≤ Δ < 7.5, Intervall über 0 und K4 vor K3; oder Δ auf schweren Fällen ≥ 15, Intervall über 0 und K4 vor K3.
- stopp: Δ < 2 und Δ auf schweren Fällen < 10.
- grauzone: sonst. Dann laufen K1, K3 und K4 auf Reserve A, und G0 wird einmal mit allen Daten neu entschieden; bleibt es Grauzone, gilt stopp.

Mit primary: hard entscheidet G0 mit denselben Schwellen nur auf den schweren Fällen.
