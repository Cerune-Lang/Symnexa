# LiseOS のカーネルを二つのリンカで比べる

[English](liseos.en.md) · [資料一覧](../README.md)

[LiseOS](https://github.com/Cerune-Lang/LiseOS) の通常ビルドは `ld.lld` を使います。Symnexa の CI では同じ `kernel.o` を Rust 版のリンカでも処理し、両方の実行ファイルを [Cerune で比較](../../examples/pc32/kernel_code.ceru)します。最後に Symnexa の出力で QEMU を起動し、GDB で `main` への到達を確認します。

## 何を比べるか

Cerune v0.12.0 で [LiseOS 62f8461](https://github.com/Cerune-Lang/LiseOS/tree/62f84619cc413decc2232e8d6214e10a5566d276) の無限ループをコンパイルしました。Windows での実測です。

| リンカ | コードの先頭 | 実行開始位置 | 先頭からのバイト数 |
| --- | --- | --- | ---: |
| ld.lld | `0xffffffff80000000` | `0xffffffff80000050` | 80 |
| Symnexa | `0xffffffff80001000` | `0xffffffff80001050` | 80 |

[Symnexa](../../src/link.rs) は先頭の 4 KiB をヘッダ用に確保し、次のページから命令を配置します。今回の例では両方のコードが 117 バイトで、すべてのバイトが一致しました。絶対アドレスが命令に埋め込まれる別のプログラムでは、参照先と再配置の計算も調べる必要があります。

## 試す手順

Linux または WSL で [LiseOS の開発ツール](https://github.com/Cerune-Lang/LiseOS#ビルドと実行)と Cerune v0.12.0 を用意します。二つのリポジトリを同じ親ディレクトリに置き、Symnexa で実行します。作業には LiseOS の `build` を使うので、以前の生成物を残す場合は先に退避してください。

```sh
bash ../LiseOS/scripts/build.sh
cp ../LiseOS/build/liseos.elf ../LiseOS/build/lld.elf
cargo run --locked -- link --liseos -o ../LiseOS/build/liseos.elf ../LiseOS/build/kernel.o
python3 ../LiseOS/scripts/audit_elf.py --kernel ../LiseOS/build/liseos.elf
python3 -B examples/pc32/compare_kernel.py --build ../LiseOS/build
bash scripts/liseos-smoke.sh
```

[比較試験](../../examples/pc32/compare_kernel.py) は ELF のプログラムヘッダから実行領域を読み、Cerune はセクション表から命令を読みます。対象は実行可能なセクションが一つで、その内容が実行領域全体に対応する現在のカーネルです。読取りを許可するのは `lld.elf` と `liseos.elf` のコピーだけです。HIR・MIR・SSA・VM で正常な組と、入口をコードの直後に置いた場合、末尾の 1 バイトを変えた場合、ファイルを途中で切った場合を照合します。

1 ファイルの読取り上限は 65,536 バイトです。開発版 Cerune で保存した IR・VM も比べるには、比較コマンドに `--cerune <実行ファイル> --saved` を追加します。

[起動試験](../../scripts/liseos-smoke.sh) は比較後の Symnexa 製 ELF をそのまま ISO に入れます。通常のビルドに戻すときは LiseOS で `bash scripts/iso.sh` を実行します。

[リンカの実装](../design/linking.ja.md)
