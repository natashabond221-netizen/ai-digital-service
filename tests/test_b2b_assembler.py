from backend.agents.content.factory import assembler as asm


def test_norm_cmd_has_target_and_pad():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=False)
    joined = " ".join(cmd)
    assert "scale=720:1280" in joined
    assert "tpad=stop_mode=clone" in joined       # стоп-кадр в конце
    assert "apad" in joined                        # тишина в конце
    assert "anullsrc" not in joined                # звук клипа сохраняется


def test_norm_cmd_muted_uses_anullsrc():
    cmd = asm.build_norm_cmd("in.mp4", "out.mp4", muted=True)
    joined = " ".join(cmd)
    assert "anullsrc" in joined                     # немой клип глушится на уровне клипа
    assert "tpad=stop_mode=clone" in joined         # стоп-кадр всё равно есть


def test_compute_offsets():
    # 3 сцены по 3.0с, XF=0.5 → O0=3-0.5=2.5, O1=6-1.0=5.0
    offs = asm.compute_offsets([3.0, 3.0, 3.0])
    assert offs == [2.5, 5.0]


def test_concat_cmd_uses_xfade_and_acrossfade_not_amix():
    cmd = asm.build_concat_cmd(["n0.mp4", "n1.mp4"], [3.0, 3.0], "final.mp4")
    joined = " ".join(cmd)
    assert "xfade=transition=fade" in joined
    assert "acrossfade" in joined
    assert "adelay" not in joined and "amix" not in joined   # голоса ТОЛЬКО acrossfade
    assert "bt709" in joined                                  # против чёрного QuickTime
    assert "profile:v" in joined and "main" in joined
