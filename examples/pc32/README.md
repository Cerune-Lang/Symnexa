# 再配置を書き込んだ4バイトを照合する

[English](README.en.md)

## 参照先までの距離を計算する

例として、参照先がオフセット19、書き込む位置がオフセット2、加数が−4の場合を考えます。位置はどちらも先頭を0とします。

```text
参照先 − 書込み位置      加数     符号付き32ビット      下位バイトから4バイト
    19 − 2          + (−4)    →       13          →     0d 00 00 00
```

[pc32::encode](lib/pc32.ceru) に位置の差 `17` と加数 `-4` を渡すと、変位と4バイトをまとめて返します。32ビットに収まらない場合は `Overflow` を返します。[テスト](field_test.ceru)はファイルを使わず、正負の変位、上限と下限、その1つ外側、64ビットの両端にある値の組合せを検査します。

Symnexaのルートで、[プロジェクト](../../Cerune.toml)の検査、4経路での試験、[アプリのファイル権限](../../Cerune.permissions.toml)の確認ができます。

```sh
cerune project check --manifest Cerune.toml --allow-read .
cerune project test --manifest Cerune.toml --tests Cerune.test.toml --allow-read .
cerune project plan pair-exec --manifest Cerune.toml
```

下の手順で `pair-input` に2個のObjectを用意したら、最後のコマンドに表示された `permissions-sha256` を `<SHA-256>` に入れて実行します。入力は `first.o` と `second.o`、新規に作るファイルは `pair.elf` です。

```sh
cerune project run pair-exec --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root pair-input
```

## 同じ位置を指す名前を調べる

[origins](origins.ceru) は Cerune が生成した x86-64 の ELF64・COFF Object を読み、ソースと MIR の命令が機械語のどこに対応するかを調べます。Symnexa のルートで次の例を試せます。空の `target/inspect` ディレクトリを作り、`project plan` で読取り対象が `input.o` だけであることを確認します。

```sh
mkdir -p target/inspect
printf 'print(7 * 8);\n' > target/inspect/value.ceru
cerune emit-obj target/inspect/value.ceru --target x86_64-unknown-linux-gnu --annotate-origins -o target/inspect/input.o
cerune project plan origins --manifest Cerune.toml
cerune project run origins --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root target/inspect
```

`<SHA-256>` には計画に表示された `permissions-sha256` を入れます。最後のコマンドに `-- 3264` のように `.text` の先頭からのバイト数を十進数で追加すると、その位置の名前をシンボル表の順に表示します。位置はコンパイラの版や入力で変わります。次は [Cerune a3860d60](https://github.com/Cerune-Lang/Cerune/tree/a3860d60edfd74d2aa16657e3ec248f61acf3fac) での例です。

```text
cerune_origin_mir_main_bb0_block_lir1
cerune_origin_mir_main_bb0_i0_lir2
cerune_origin_n2_main_2
```

この位置では、MIR のブロック 0 とその命令 0、ソースのノード 2 をたどれます。集計ではこの3行を1か所と数えます。

| 項目 | 数え方 |
| --- | --- |
| `symbols`, `name_bytes` | ELF は空の先頭行の次から、COFF は先頭行から数えたシンボル数と名前の合計バイト数。終端の NUL と埋め草は除外 |
| `source`, `mir`, `origin_bytes` | 実行用セクションに定義された `cerune_origin_n` ＋数字と `cerune_origin_mir_` で始まる名前の件数と合計バイト数 |
| `positions`, `shared`, `max_at_one` | 出自の名前がある位置の数、うち複数の名前がある位置の数、1か所の最大件数 |

既定の読取り上限は 65,536 バイトです。大きなファイルを調べるときは、`--max-bytes` に `input.o` のバイト数を指定します。次は Windows で [Ribuné](https://github.com/Cerune-Lang/Ribune/tree/b258ae564fb0adac251e67657d7b87f054b0d3e7) の Linux 向け Object を `target/inspect/input.o` として読む例です。

```sh
cerune project build native origins --manifest Cerune.toml --allow-read . --target x86_64-pc-windows-msvc --linker <clang> -o target/origins --array-heap-limit 1073741824
target/origins/program.exe --cerune-runtime-v1 --file-root target/inspect -- --max-bytes 67108864
```

この例は最大 67,108,864 バイトを読みます。Cerune は入力の上限 1 バイトにつき配列用に 8 バイトを予約し、位置ごとの集計にも配列を使います。大きな入力なら、実行時の `--max-bytes` とビルド時の `--array-heap-limit` を合わせて調整します。

| 診断 | 停止した時点 |
| --- | --- |
| `invalid-limit` | 入力の上限が `std:fs::bytes` の最大値 2,147,483,647 を超えたとき |
| `budget-exceeded` | ファイルを開く前に、読取りの予約が配列の残り容量を超えたとき |
| `limit-exceeded` | 指定バイト数まで読んだ後に、続きの 1 バイトを確認したとき。この 1 バイトも消費数に含みます |

[検証に使った入力](https://github.com/Cerune-Lang/Cerune/issues/610#issuecomment-7879487443) は出自の名前が841,745件、位置が412,791か所です。ELF の読取りは実行用セクション1個と、そこを指す RELA 表が最大1個の入力に対応します。集計時は表の中に複数の行があっても元のバイト列を保ちます。リンクの例は従来どおり1件を適用します。

### 位置ごとの名前を数える

1つの位置に全シンボルが集まっても件数が収まるよう、[集計処理](origins.ceru)は行数から必要なビット数を求めます。100万行なら20ビットで表せるので、64ビットの1語に3か所分を入れます。最後の命令の直後にも名前を付けられるため、集計範囲は位置0から `.text` の長さまでです。

例えば [100万行の ELF](https://github.com/Cerune-Lang/Cerune/issues/610#issuecomment-7880781394) の `.text` は4,059,119バイトです。4,059,120か所の件数表に使う配列は10,824,320バイトです。ファイルを読むための配列と、指定した位置の名前を表示するための配列にも容量を確保してください。

### ソース名と MIR 名が重なる位置を数える

機械語の何か所からソースと MIR の両方をたどれるかを調べるには、`--by-kind` を付けます。上で作った `input.o` を使って実行します。

```sh
cerune project run origins --manifest Cerune.toml --allow-read . --permissions-sha256 <SHA-256> --file-root target/inspect -- --by-kind
```

Cerune v0.12.0 で上の Linux 向けの例を試すと、通常の集計の直前に次の1行が加わります。

```text
{source_only: 0, mir_only: 1, both: 12}
```

ソース名だけの位置が0か所、MIR 名だけの位置が1か所、両方の名前がある位置が12か所です。合計の13か所が `positions` です。例えば、同じ位置にソース名だけが2件あれば、`source_only` と `shared` がそれぞれ1増えます。その位置に MIR 名が加わると、`source_only` が1減り、`both` が1増えます。

読取り上限と位置も指定するときは、末尾を `-- --max-bytes 65536 --by-kind 3264` にします。指定位置の名前に続けて、ファイル全体の内訳と通常の集計を表示します。

`--by-kind` を付けると、各位置でソース名と MIR 名の有無を記録するために2ビットを追加します。上の100万行の例では1か所に22ビット、64ビットの1語に2か所分を使い、件数表は16,236,480バイトになります。

### Windows の Object を調べる

上の例で `emit-obj` のターゲットを `x86_64-pc-windows-msvc` に変更します。新しい出力先に同じ名前の `input.o` を作り、`--file-root` にそのディレクトリを指定します。ファイルの先頭2バイトが `64 86` のとき、[COFF の読取り](lib/coff.ceru)を使います。

Sashimi が生成する通常の AMD64 COFF が対象です。最初の実行用セクションは `.text` で、セクションの総数は2または3、各シンボルは補助行を持たない18バイトの1行です。8バイト以下の名前は行内から、それより長い名前は文字列表から読みます。ファイル内の位置を検査してから名前をまとめて表示します。リンク用の入力は引き続き ELF です。

[比較試験](compare.py) は出自なし・MIR・SSA の Object に対し、`nm -p -P input.o` と4経路の集計と表示順を照合します。例えば `print(7 * 8);` の位置は、手元の Cerune 開発版で Linux 向けが `-- 3264`、Windows 向けが `-- 3273` でした。どちらも上の3つの名前を返します。

### 保存したアプリで出自を確認する

[Cerune #642](https://github.com/Cerune-Lang/Cerune/pull/642) の開発版を使い、リポジトリのルートで次のコマンドを実行します。[実行に必要なツール](#実行する)を先に用意してください。

```sh
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa --saved-origins
```

`origins` に許可する操作は `input.o` の読取りだけです。試験は配列に使える容量ごとに IR と VM を保存し、同じ設定の入力で再利用します。既定値のほか、64 KiB で予約失敗、528 KiB で同じ位置を指す多数の名前を検証します。

HIR・MIR・SSA・VM と保存後の IR・VM で、同じ入力の表示と実行記録を照合します。出自の一覧を読むと既定の4,096件を超えるため、試験では記録を65,536件・16 MiBまで許可し、末尾の状態が `complete` であることも確かめます。ELF と COFF の名前は `nm`、リンク後のアドレスは Rust 版の出力でも確かめます。読取りが止まった場合は、理由、読んだバイト数、ノード番号、ソース位置まで比べます。`--saved-apply` と `--saved-pair` も併用できます。

### リンク後の同じ位置を調べる

Symnexa が生成した実行ファイルも、読取り用ディレクトリに `input.o` という名前で置いて `origins` に渡せます。`ET_REL` のシンボル値は入力セクション内の位置です。`ET_EXEC` では仮想アドレスから `.text` の開始アドレスを引きます。複数の入力をリンクした場合は、[配置による移動量](../../docs/design/linking.ja.md) を加えた位置を指定します。

[比較試験](compare.py) では `input.S` に2つの名前を付けます。リンク前は `1`、リンク後は `0xffffffff80001001` を指し、どちらも `-- 1` で2件を読めます。読取りでは再配置が0件の表も扱えます。`apply` の入力は引き続き再配置が1件の `ET_REL` です。

## オブジェクトのバイト列を読む

[Cerune v0.12.0](https://github.com/Cerune-Lang/Cerune/releases/tag/v0.12.0) を用意してください。

[ELF の読取り](lib/elf.ceru)では、[`std:bytes`](https://github.com/Cerune-Lang/Cerune/blob/v0.12.0/src/standard/bytes.ceru) の `read_le(borrow data, 40, 8)` でオフセット40から8バイトを読み、セクション表の位置を求めます。8バイトそろえば `Some`、足りなければ `None` が返ります。`section` は指定した行に64バイトそろっていることを確かめ、必要な8項目をファイルに並ぶ順に読みます。各読取りの `?` は、`Some` から値を取り出し、`None` ならその場で呼出し元へ返します。変位の書込みには `encode_u32_le` を使います。

[セクション表の試験](section_test.ceru)は、先頭の1バイトに続けて64バイトの行を2本置きます。2行目の8項目を上位バイトまで照合し、末尾を1バイト削ると `None` が返ることを確かめます。`[u8]` の1要素を8バイトと数えるため、[配列の割当て上限](../../Cerune.test.toml)は129 × 8 = 1,032バイトです。

[文字列表の試験](name_test.ceru)は `main` の範囲 `[2, 6)` と、末尾の `in` の範囲 `[4, 6)` を読み取ります。表を1バイト短くすると、ファイル内に終端の NUL が残っていても表の外にあるため `None` が返ります。その後も表の先頭にある空の名前は `[1, 1)` として読めます。固定長配列を借り、動的配列の割当て上限を 0 にして4経路で照合します。

名前は [Repolarium](https://github.com/Cerune-Lang/Repolarium/tree/7a171ef) と同じ `find` で終端の NUL を探します。文字列表の末尾までに NUL があれば、その手前までを借りて UTF-8 を検査します。後で照合する名前だけをコピーします。

[比較試験](compare.py)では、参照側と定義側がともに `水鳥` なら変位は13です。定義側で公開した `mainly` は入口の `main` と区別します。見た目が同じ `é` でも、1文字で書いた名前と `e` にアクセントを加えた名前は元のバイト列が異なるため、一致しません。文字列表の直後にしか NUL がない名前や、不正な UTF-8 を含むシンボル名・セクション名は、出力ファイルを作る前に診断します。

### どちらの入力で止まったかを調べる

[2 入力の例](pair.ceru) では `first.o` を読み、ELF を検査してから `second.o` を開きます。[比較試験](compare.py) では 2 個目のファイルを置かず、最初のファイルの内容とサイズを変えます。

| first.o | 読取り回数 | 結果 |
| --- | ---: | --- |
| 63 バイト | 1 | ヘッダーが短いため、アプリが形式の誤りを表示 |
| セクション表の末尾が1バイト不足 | 1 | `invalid section table` |
| セクション表の位置が 2⁶⁴ − 1 | 1 | `invalid section table` |
| セクション名の表の番号が 0 | 1 | `invalid section name table` |
| 65,536 バイト | 2 | 1 個目を受け取り、2 個目で `not-found` |
| 65,537 バイト | 1 | 1 個目が読取り上限を超え、`limit-exceeded` |

HIR・MIR・SSA・VM で記録の有無を変え、終了コード、出力、診断、ディレクトリの内容を照合します。読取りで止まったときは `cerune debug-trace` で最後の `read-bytes` の位置と呼出し元を確認します。

## 実行するファイルを選ぶ

| `cerune run` に渡すファイル | 読み込むファイル | 保存するファイル |
| --- | --- | --- |
| [apply.ceru](apply.ceru) | `input.o` | `text.bin` |
| [pair.ceru](pair.ceru) | `first.o`、`second.o` | `text.bin` |
| [pair_exec.ceru](pair_exec.ceru) | `first.o`、`second.o` | `pair.elf` |

[Cerune.toml](Cerune.toml) に3本の入口を登録しています。Cerune v0.12.0 では `cerune project list --manifest examples/pc32/Cerune.toml` で確認できます。

各行は1本のプログラムです。2入力の例はどちらも [lib/pair_link.ceru](lib/pair_link.ceru) の関数を呼びます。`lib/` には共有する関数と型を置いています。表のファイルの `fn main` はリンカ例を起動します。以下に出てくるオブジェクト内の `main` は、リンクしたプログラムがどのアドレスから始まるかを示すシンボルです。

[apply.ceru](apply.ceru) は `input.o` の再配置表とシンボル表から、書込み位置 `P`、参照先シンボルの位置 `S`、加数 `A` を読みます。`R_X86_64_PC32` の値は `S + A - P` です。書込み位置は `.text` 内にあり、参照先の `anchor` は `.text` または読み取り専用の `PROGBITS` セクションにあります。

| [入力](input.S) | 式 | 書き込む4バイト | ELFの入口 |
| --- | --- | --- | --- |
| 前方にある `anchor` | `8 - 4 - 2 = 2` | `02 00 00 00` | `0xffffffff80001001` |
| 後方にある `anchor` | `0 - 4 - 3 = -7` | `f9 ff ff ff` | `0xffffffff80001002` |
| `.rodata` 内、コード長8または4,096 | `4096 + 19 - 4 - 2 = 4109` | `0d 10 00 00` | `0xffffffff80001001` |
| `.rodata` 内、コード長4,097 | `8192 + 19 - 4 - 2 = 8205` | `0d 20 00 00` | `0xffffffff80001001` |

式の位置は `.text` の先頭から数えます。Rust版はコードの直後を4,096バイト単位で切り上げ、そこに `.rodata` を配置します。先頭の入力セクション `.rodata.prefix` は3バイトです。続く `.rodata.values` は16バイト揃えなのでオフセット16から始まり、その中のオフセット3にある `anchor` は `.rodata` の先頭から19バイトの位置に来ます。

Ceruneはコードセクションをコピーし、該当する4バイトを書き換えて `text.bin` に新規保存します。表示する入口は、LiseOS用のコード配置先 `0xffffffff80001000` に `main` のセクション内オフセットを足した値です。入力は最大64 KiBのx86-64 ELF64オブジェクトで、`main` を定義する実行可能セクションが1個あり、参照先も同じオブジェクト内に定義されている必要があります。

## 別のオブジェクトの定義を参照する

[pair.ceru](pair.ceru) は `first.o`、`second.o` の順に各入力のコードを配置し、間をゼロで埋めます。[参照側](caller.S)の再配置に記録されたシンボル番号は、そのオブジェクト内の番号です。そこから文字列表で名前を読み、[定義側](provider.S)の公開シンボルの名前と末尾まで照合します。名前が一致すると、定義側コードの配置先にシンボルのオフセットを足して参照先を求められます。

| 入力順 | `.text` 先頭からの参照先・書込み位置 | 変位 | 書き込むバイト | `main` の入口 |
| --- | --- | ---: | --- | --- |
| 参照側 → 定義側 | `19 - 4 - 2` | 13 | `0d 00 00 00` | `0xffffffff80001001` |
| 定義側 → 参照側 | `3 - 4 - 10` | -11 | `f5 ff ff ff` | `0xffffffff80001009` |

参照側は7バイトで8バイト揃え、定義側は5バイトで16バイト揃えです。たとえば定義側を先に置くと、次のコードはオフセット8から始まり、その中のオフセット2を書き換えます。次のコマンドは表の1行目を実行します。新しいディレクトリを使ってください。

```sh
mkdir pair-input
clang --target=x86_64-unknown-linux-gnu -c examples/pc32/caller.S -o pair-input/first.o
clang --target=x86_64-unknown-linux-gnu -c examples/pc32/provider.S -o pair-input/second.o
cerune run examples/pc32/pair.ceru --file-root pair-input
```

この例は各入力に1つの実行可能セクションを使い、その中で定義された名前を扱います。再配置は2入力合わせて1件、入力と保存するコードの上限はそれぞれ64 KiBです。`GLOBAL` と `WEAK` の定義を名前解決に使い、Rust版と同じく同名の公開定義が複数あれば保存前に終了します。未解決や重複のときは理由と該当する名前のバイト列を表示します。比較試験では、入力順の反転、シンボル名の変更、弱い定義、名前の末尾だけが異なる定義、同名のローカル定義、公開名の重複を確認します。

### 外部関数にジャンプする

2 ファイルの例では `R_X86_64_PC32` と `R_X86_64_PLT32` を扱います。後者は外部関数へのジャンプに使われます。この例では関数の実体がもう一方の入力にあるので、その位置に直接ジャンプできます。定義側の再配置表は、表がない場合も 0 行の場合も受け付けます。0 行でも参照先のセクションと行の大きさを検査します。

例えば、`main` が 5 バイトのジャンプで `ribune_answer` に処理を渡す場合を考えます。両方のコードを 16 バイト単位で配置すると、次のようになります。

| 先に置くコード | 次の命令の位置 | 関数の位置 | 書き込む変位 |
| --- | ---: | ---: | ---: |
| `main` | 5 | 16 | 11 |
| `ribune_answer` | 37 | 0 | −37 |

[比較試験](compare.py) は Clang でこの例を作ります。[Sashimi #24](https://github.com/Cerune-Lang/Sashimi/pull/24) の `object-pair` が生成したファイルを試すときは、下の比較コマンドに `--sashimi-objects <first.o と second.o のあるディレクトリ>` を追加します。試験は入力を一時フォルダにコピーし、Rust 版と HIR・MIR・SSA・VM の入口、書き込んだ 4 バイト、実行用セグメントを照合します。

## 入口とロード先を持つELFを保存する

同じ `first.o` と `second.o` を使って次を実行すると、[pair_exec.ceru](pair_exec.ceru) が `pair-input/pair.elf` を新規保存します。

```sh
cerune run examples/pc32/pair_exec.ceru --file-root pair-input
readelf -h -l pair-input/pair.elf
```

`Entry point address` は上表の `main`、`LOAD` 行はファイルのどのバイトをどのアドレスへ置くかを示します。先頭の入力順なら、ファイルのオフセット `0x1000` から21バイトが `0xffffffff80001000` に対応します。読み取り・実行用のセグメント1個でコードを表す例なので、他に配置すべきデータがある入力は保存前に診断します。比較試験はRust版ELFから同じ権限のセグメントを選び、入口、ロード先、長さ、整列、再配置後の全バイトを照合します。LiseOSの起動には、今後Limineの要求データを含むセグメントも必要です。

## 実行する

LinuxでRust、Python 3、Clang、GNU objcopy・nm、Cerune v0.12.0を用意し、Symnexaのルートで実行します。Rust版の比較を始めた時点のコミットは [`70489b5`](https://github.com/Cerune-Lang/Symnexa/commit/70489b57c072d47776bc6d8d6f578c54520b37bb) です。

```sh
cargo build
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa
```

[比較試験](compare.py)はケースごとに入力オブジェクトを組み立て、Rust版とCeruneのHIR・MIR・SSA・VMに同じバイトを渡します。Rust版の `ET_EXEC` から入口と `.text` を取り出し、Ceruneの表示と保存内容に照合します。`nm -P` でRust版の `anchor` のアドレスを読み、書込み位置・変位・加数から得られる値とも照合します。桁あふれの3例では、32ビットの上限・下限と、セクション間の距離を加えると初めて上限を超える入力を試します。Rust版はエラー終了し、Ceruneの例は `PC32 overflow` を表示して保存前に戻ります。

[Cerune の開発版](https://github.com/Cerune-Lang/Cerune/commit/f67b6feb63dfe82cad72509915ca71d2e9041292)で保存後の実行も試すには、上のコマンドの末尾に `--saved-apply` を加えます。試験は `apply` の権限が `input.o` の読取りと `text.bin` の新規保存だけであることを確かめ、IR と VM のファイルを一度ずつ作ります。各ファイルを読み戻し、成功する5例で入口・変位・全バイトを、桁あふれの3例で表示と出力ファイルが作られなかったことを確認します。

## 2個の Object を保存したアプリでリンクする

[Cerune #641](https://github.com/Cerune-Lang/Cerune/pull/641) の開発版では、`--saved-pair` を加えると、`pair` と `pair-exec` をそれぞれ IR と VM に一度ずつ保存し、入力を変えて繰り返し使えます。

```sh
python3 examples/pc32/compare.py --cerune /path/to/cerune --symnexa target/debug/symnexa --saved-pair
```

| アプリ | 読み込むファイル | 新しく作るファイル | 照合する内容 |
| --- | --- | --- | --- |
| `pair` | `first.o`、`second.o` | `text.bin` | 入口、変位、再配置後の機械語 |
| `pair-exec` | 同じ2個 | `pair.elf` | Rust 版の入口と実行用セグメント、Cerune の HIR で作った ELF の全バイト |

4通りのソース実行と2通りの再生で、アプリごとに表示と実行記録を比べます。入力順、未定義の名前、重複した名前、不正な UTF-8 など18例を試します。たとえば、コード以外にも配置すべきデータがある例では、`pair` は機械語を保存し、`pair-exec` は理由を表示して ELF を作る前に戻ります。

[Sashimi の試験](https://github.com/Cerune-Lang/Sashimi/blob/fa6c0057bce3e8aa577b39b155ad4f11ac5a7778/scripts/check-object-pair.sh)が作った2個を使うときは、`--sashimi-objects` に結果の `hir` ディレクトリを指定します。`--saved-apply` も同時に指定できます。
