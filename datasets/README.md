# Datasets and provenance

## Real-photo benchmark

The initial benchmark uses 100 individual objects from Columbia University’s COIL-100 turntable collection. RETRACE uses four real views per identity. The 0° and 120° views form the gallery. The 45° and 210° views are held out as queries. Drawing multiple views from the same query identity allows identity-based scoring within a split. The train, validation, and test splits have disjoint identities. Some identities supply query views and have no gallery entry.

`coil100.csv` describes what is visible in each reference view. `coil100-kannada.csv` has paired Kannada and mixed descriptions for a subset. The experiment records the generated translations and compares the same test identities in English and before and after translation. Route/time records are simulated and correlated with identity by design, and perturbations of held-out images are generated for stress tests. Images in this archive are controlled turntable views of small household items and toys. The covered categories and capture settings differ from field inventory. [COIL-100 source and citation](https://www1.cs.columbia.edu/CAVE/software/softlib/coil-100.php)

The Columbia release page provides the research archive without an explicit redistribution license. Download images from the maintainer for research, cite Nene, Nayar and Murase (CUCS-006-96), and check reuse terms with Columbia before redistribution. The repository includes original labels and preparation code. Raw COIL images remain outside the distribution.

```sh
mkdir -p runtime
curl --fail --location 'https://www.cs.columbia.edu/CAVE/databases/SLAM_coil-20_coil-100/coil-100/coil-100.zip' -o runtime/coil-100.zip
python -m retrace.dataset --coil-archive runtime/coil-100.zip --output runtime/quality-dataset.json
python -m retrace.evaluation runtime/quality-dataset.json --ocr --output experiments/quality.json
```

## Transit-specific captures

Collect front, rear, side, and detail photographs of consented belongings. Include different physical copies of the same model. Treat independent camera sessions as useful background and lighting variation. Use backpacks, wallets, umbrellas, bottles, headphones and electronics. Assign an identity label at capture time and retain provenance. Put all images of a physical identity in one partition. Flag different look-alike objects with a shared group. Add the following CSV to import authorized local or public imagery.

```csv
identity,role,path,category,color,brand,distinctive,lookalike_group,description_en,description_kn,description_mixed,source,license
```

Give each identity one or more distinct gallery and query views and use consistent source and license information. `python -m retrace.dataset --local-manifest path/to/authorized.csv` checks duplicate files and isolates look-alike families in the same split. If using catalog imagery, preserve the distinction between a catalog SKU and a verified physical item. Amazon Berkeley Objects publishes CC BY 4.0 turntable photographs and can support a separate catalog-level study. [ABO license and dataset description](https://registry.opendata.aws/amazon-berkeley-objects/)

## Synthetic systems workload

`python -m retrace.benchmark --sizes 10000 100000 1000000` generates independent seeded query vectors and normalized database vectors. Choose a clustered or IID workload. Report dimensionality, resident memory, exposed index parameters, exact relative ANN recall, and measured latency. These tests characterize vector retrieval and storage costs.

## Licensed catalog supplement

`abo-catalog-supplement.csv` records 18 product listings across the six requested item categories. The bundled `abo-catalog/` sample contains 54 inspected JPEGs, nine per category, with a checksum manifest. It supports demo and category coverage. An Amazon listing identifies a product SKU, so the catalog supplement is excluded from the physical-identity experiment and its metrics. Mark catalog mockups or bundled products during inspection.

```sh
python scripts/fetch_catalog.py
```

Catalog data and photographs © Amazon.com under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Dataset and benchmark construction credit goes to Matthieu Guillaumin, Thomas Dideriksen, Kenan Deng, Himanshu Arora, Jasmine Collins, and Jitendra Malik. The script requests resized copies and creates sanitized JPEGs. The descriptions use the visible item on inspection where a catalog title and photograph disagree. [Maintainer attribution and data documentation](https://amazon-berkeley-objects.s3.amazonaws.com/README.md)

For an independent physical-item evaluation, use the [field collection kit](field-evaluation/README.md).
