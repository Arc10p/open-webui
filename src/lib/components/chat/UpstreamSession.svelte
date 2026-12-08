<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { WEBUI_API_BASE_URL } from '$lib/constants';

	export let chatId: string;
	export let inputId = 'chat-input';

	type Snapshot = {
		status: 'idle' | 'running' | 'failed';
		messages: { id: string; role: 'user' | 'assistant'; content: string }[];
	};

	let snapshot: Snapshot | null = null;
	let prompt = '';
	let error = '';
	let reading = false;
	let sending = false;
	let uncertain = false;
	let following = true;
	let transcript: HTMLDivElement;
	const controller = new AbortController();

	const request = async (input?: string): Promise<Snapshot> => {
		const url = `${WEBUI_API_BASE_URL}/external-chats/${encodeURIComponent(chatId)}`;
		const options: RequestInit = {
			cache: 'no-store',
			signal: controller.signal,
			headers: {
				Authorization: `Bearer ${localStorage.token}`,
				...(input === undefined ? {} : { 'Content-Type': 'application/json' })
			},
			...(input === undefined
				? {}
				: { method: 'POST', body: JSON.stringify({ input }) })
		};
		const response = await fetch(input === undefined ? url : `${url}/input`, options);
		const body = await response.json();
		if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : '上游请求失败。');
		return body as Snapshot;
	};

	const apply = async (next: Snapshot) => {
		if (controller.signal.aborted) return;
		snapshot = next;
		await tick();
		if (following && transcript) transcript.scrollTop = transcript.scrollHeight;
	};
	const describe = (cause: unknown) => (cause instanceof Error ? cause.message : '上游请求失败。');

	const refresh = async () => {
		if (reading || sending) return;
		reading = true;
		try {
			await apply(await request());
			error = '';
			uncertain = false;
		} catch (cause) {
			if (!controller.signal.aborted) error = describe(cause);
		} finally {
			reading = false;
		}
	};

	const send = async () => {
		const input = prompt.trim();
		if (!input || !snapshot || snapshot.status === 'running' || reading || sending || uncertain) return;
		sending = true;
		error = '';
		try {
			await apply(await request(input));
			prompt = '';
		} catch (cause) {
			if (!controller.signal.aborted) {
				uncertain = true;
				error = `${describe(cause)} 先刷新确认是否已送达；不会自动重发。`;
			}
		} finally {
			sending = false;
		}
	};

	onMount(() => {
		void refresh();
		const poll = window.setInterval(() => {
			if (snapshot?.status === 'running' && !document.hidden) void refresh();
		}, 2500);
		return () => {
			controller.abort();
			window.clearInterval(poll);
		};
	});
</script>

<div class="flex h-full min-h-0 flex-1 flex-col pt-2">
	<div class="mx-auto flex w-full max-w-3xl items-center justify-between gap-2 px-4 py-2">
		<div class="text-xs text-base-500">上游会话 · 由上游管理历史和回复</div>
		<button type="button" disabled={reading || sending} on:click={refresh}
			class="rounded-lg px-2 py-1 text-sm hover:bg-base-100 disabled:opacity-50 dark:hover:bg-base-800">
			刷新历史
		</button>
	</div>

	<div
		role="region"
		aria-label="上游聊天记录"
		class="min-h-0 flex-1 overflow-auto px-4"
		bind:this={transcript}
		on:scroll={() => {
			following = transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight < 25;
		}}
	>
		<div class="mx-auto flex w-full max-w-3xl flex-col gap-5 py-4">
			{#each snapshot?.messages ?? [] as message}
				<div class="flex {message.role === 'user' ? 'justify-end' : ''}">
					<div class="max-w-[90%] min-w-0 rounded-2xl px-4 py-2 {message.role === 'user'
						? 'bg-base-100 dark:bg-base-800'
						: ''}">
						<div class="mb-1 text-xs text-base-500">{message.role === 'user' ? '你' : '上游回复'}</div>
						<p class="whitespace-pre-wrap break-words text-sm">{message.content}</p>
					</div>
				</div>
			{:else}
				{#if !error}<p class="text-center text-sm text-base-500">{reading ? '正在读取上游历史…' : '还没有消息'}</p>{/if}
			{/each}
			{#if snapshot?.status === 'running'}
				<p role="status" class="text-sm text-base-500">上游正在生成…</p>
			{:else if snapshot?.status === 'failed'}
				<p role="status" class="text-sm text-red-600">上游报告上一次生成失败。</p>
			{/if}
		</div>
	</div>

	<form class="mx-auto w-full max-w-3xl space-y-2 px-4 pb-4 pt-2" on:submit|preventDefault={send}>
		{#if error}<p role="alert" class="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">{error}</p>{/if}
		<label for={inputId} class="sr-only">发送新消息</label>
		<div class="flex items-end gap-2 rounded-2xl border border-base-200 px-3 py-2 dark:border-base-800">
			<textarea id={inputId} rows="2" bind:value={prompt} maxlength="32768"
				placeholder="输入发给上游的消息"
				class="min-w-0 flex-1 resize-none bg-transparent p-2 text-sm outline-none"
				on:keydown={(event) => {
					if (event.key === 'Enter' && !event.isComposing && (event.metaKey || event.ctrlKey)) {
						event.preventDefault();
						void send();
					}
				}}></textarea>
			<button type="submit"
				disabled={!prompt.trim() || !snapshot || snapshot.status === 'running' || reading || sending || uncertain}
				class="rounded-full bg-base-900 px-4 py-2 text-sm text-white disabled:opacity-40 dark:bg-base-100 dark:text-base-900">
				发送
			</button>
		</div>
	</form>
</div>
