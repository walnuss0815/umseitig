<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { resolve } from '$app/paths';
	import * as Card from '#lib/components/ui/card/index.js';
	import { m } from '#lib/paraglide/messages.js';

	// The third-party material Umseitig uses; NOTICE in the repository has the same list.
	const credits = [
		{
			id: 'geonames',
			name: 'GeoNames',
			licence: 'CC BY 4.0',
			url: 'https://www.geonames.org/',
			licenceUrl: 'https://creativecommons.org/licenses/by/4.0/',
			text: () => m.about_geonames()
		},
		{
			id: 'orientation',
			name: 'tinylens/image-orientation-small',
			licence: 'Apache-2.0',
			url: 'https://huggingface.co/tinylens/image-orientation-small',
			licenceUrl: 'https://www.apache.org/licenses/LICENSE-2.0',
			text: () => m.about_orientation()
		},
		{
			id: 'onnxruntime',
			name: 'ONNX Runtime',
			licence: 'MIT',
			url: 'https://github.com/microsoft/onnxruntime',
			licenceUrl: 'https://github.com/microsoft/onnxruntime/blob/main/LICENSE',
			text: () => m.about_onnxruntime()
		},
		{
			id: 'exiftool',
			name: 'ExifTool',
			licence: 'Artistic-1.0 or GPL-1.0+',
			url: 'https://exiftool.org/',
			licenceUrl: 'https://exiftool.org/#license',
			text: () => m.about_exiftool()
		},
		{
			id: 'llamacpp',
			name: 'llama.cpp',
			licence: 'MIT',
			url: 'https://github.com/ggml-org/llama.cpp',
			licenceUrl: 'https://github.com/ggml-org/llama.cpp/blob/master/LICENSE',
			text: () => m.about_llamacpp()
		},
		{
			id: 'gemma',
			name: 'Gemma 4',
			licence: 'Apache-2.0',
			url: 'https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF',
			licenceUrl: 'https://ai.google.dev/gemma/docs/gemma_4_license',
			text: () => m.about_gemma()
		},
		{
			id: 'maplibre',
			name: 'MapLibre GL JS',
			licence: 'BSD-3-Clause',
			url: 'https://maplibre.org/',
			licenceUrl: 'https://github.com/maplibre/maplibre-gl-js/blob/main/LICENSE.txt',
			text: () => m.about_maplibre()
		},
		{
			id: 'webdav',
			name: 'hacdias/webdav',
			licence: 'MIT',
			url: 'https://github.com/hacdias/webdav',
			licenceUrl: 'https://github.com/hacdias/webdav/blob/main/LICENSE',
			text: () => m.about_webdav()
		}
	];
</script>

<div class="mx-auto grid max-w-2xl gap-4 p-4">
	<p class="text-sm text-muted-foreground">
		<a href={resolve('/settings')} class="underline-offset-4 hover:underline">
			{m.settings_title()}
		</a>
	</p>
	<PageTitle title={m.about_title()} />
	<h1 class="text-xl font-semibold">{m.about_title()}</h1>
	<p class="text-sm">{m.about_text()}</p>

	<Card.Root>
		<Card.Header><Card.Title><h2>{m.about_credits()}</h2></Card.Title></Card.Header>
		<Card.Content>
			<ul class="grid gap-4" aria-label={m.about_credits()}>
				{#each credits as credit (credit.id)}
					<li class="grid gap-1 text-sm" data-testid="credit-{credit.id}">
						<p class="font-medium">
							<a
								href={credit.url}
								target="_blank"
								rel="noopener noreferrer"
								class="underline underline-offset-4"
							>
								{credit.name}
							</a>
							·
							<a
								href={credit.licenceUrl}
								target="_blank"
								rel="noopener noreferrer"
								class="underline underline-offset-4"
							>
								{credit.licence}
							</a>
						</p>
						<p class="text-muted-foreground">{credit.text()}</p>
					</li>
				{/each}
			</ul>
		</Card.Content>
	</Card.Root>
	<p class="text-sm">
		<a
			href="/THIRD_PARTY_LICENSES.txt"
			target="_blank"
			rel="external noopener noreferrer"
			class="underline underline-offset-4"
			data-testid="third-party-licenses"
		>
			{m.about_libraries()}
		</a>
	</p>
</div>
