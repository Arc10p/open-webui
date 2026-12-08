<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { WEBUI_API_BASE_URL } from '$lib/constants';
	import { showSidebar } from '$lib/stores';

	type Summary = { id: string; title: string };
	type Conversation = Summary & {
		status: 'idle' | 'running' | 'failed';
		messages: { id: string; role: 'user' | 'assistant'; content: string }[];
	};

	let sessions: Summary[] = [];
	let active: Conversation | null = null;
	let selected = '';
	let draft = '';
	let error = '';
	let busy = false;
	let refreshing = false;
	let mounted = false;
	let uncertain = false;

	const request = async <T,>(path = '', body?: object): Promise<T> => {
		const response = await fetch(`${WEBUI_API_BASE_URL}/external-chats${path}`, {
			method: body === undefined ? 'GET' : 'POST',
			cache: 'no-store',
			headers: {
				Authorization: `Bearer ${localStorage.token}`,
				...(body === undefined ? {} : { 'Content-Type': 'application/json' })
			},
			body: body === undefined ? undefined : JSON.stringify(body),
			signal: AbortSignal.timeout(50000)
		});
		const data = await response.json();
		if (!response.ok) {
			throw new Error(typeof data.detail === 'string' ? data.detail : '上游请求失败。');
		}
		return data as T;
	};

	const describe = (cause: unknown) => (cause instanceof Error ? cause.message : '请求失败。');
	const loadList = async () => {
		sessions = (await request<{ sessions: Summary[] }>()).sessions;
	};
	const read = async (id: string) => {
		const result = await request<Conversation>(`/${encodeURIComponent(id)}`);
		if (mounted && selected === id) active = result;
	};
	const rememberAddress = (id: string) =>
		goto(`/external-chats?session=${encodeURIComponent(id)}`, {
			replaceState: true,
			keepFocus: true,
			noScroll: true
		});
	const select = async (id: string, updateAddress = true) => {
		if (busy || refreshing) return;
		busy = true;
		active = null;
		draft = '';
		selected = id;
		uncertain = false;
		error = '';
		try {
			await read(id);
			if (updateAddress) await rememberAddress(id);
		} catch (cause) {
			error = describe(cause);
		} finally {
			busy = false;
		}
	};
	const create = async () => {
		if (busy || refreshing) return;
		busy = true;
		error = '';
		try {
			const result = await request<Conversation>('', {});
			if (!mounted) return;
			selected = result.id;
			active = result;
			sessions = [result, ...sessions.filter(({ id }) => id !== result.id)];
			draft = '';
			uncertain = false;
			await rememberAddress(result.id);
		} catch (cause) {
			error = describe(cause);
		} finally {
			busy = false;
		}
	};
	const refresh = async (manual = false) => {
		if (refreshing || busy) return;
		refreshing = true;
		try {
			if (manual) await loadList();
			if (selected) await read(selected);
			error = '';
			if (manual) uncertain = false;
		} catch (cause) {
			error = describe(cause);
		} finally {
			refreshing = false;
		}
	};
	const send = async () => {
		const input = draft.trim();
		if (!input || busy || refreshing || uncertain || !active || active.status === 'running') return;
		busy = true;
		error = '';
		try {
			active = await request<Conversation>(`/${encodeURIComponent(active.id)}/input`, { input });
			draft = '';
		} catch (cause) {
			uncertain = true;
			error = `${describe(cause)} 请先刷新确认是否已送达，不会自动重发。`;
		} finally {
			busy = false;
		}
	};
	onMount(() => {
		mounted = true;
		const id = new URLSearchParams(location.search).get('session');
		refreshing = true;
		void loadList()
			.then(async () => {
				refreshing = false;
				if (id && mounted) await select(id, false);
			})
			.catch((cause) => {
				error = describe(cause);
				refreshing = false;
			});
		const timer = window.setInterval(() => {
			if (active?.status === 'running' && !document.hidden) void refresh();
		}, 2500);
		return () => {
			mounted = false;
			window.clearInterval(timer);
		};
	});
</script>

<svelte:head><title>外部会话 · Open WebUI</title></svelte:head>

<div class="h-full min-h-0 w-full overflow-auto px-4 py-5 sm:px-7">
	<div class="mx-auto flex max-w-4xl flex-col gap-5">
		<header class="flex flex-wrap items-start justify-between gap-3">
			<div>
				<div class="flex items-center gap-3">
					{#if !$showSidebar}
						<button class="rounded-lg border px-2 py-1 text-sm" on:click={() => showSidebar.set(true)} aria-label="打开侧栏">☰</button>
					{/if}
					<h1 class="text-xl font-semibold">外部会话</h1>
				</div>
				<p class="mt-1 text-sm text-base-500">历史和回复由上游保存。这里只读历史、发送新输入，不注入本地记忆。</p>
			</div>
			<div class="flex gap-2">
				<button class="rounded-lg border px-3 py-2 text-sm disabled:opacity-50" disabled={busy || refreshing} on:click={() => refresh(true)}>刷新</button>
				<button class="rounded-lg bg-base-900 px-3 py-2 text-sm text-white disabled:opacity-50 dark:bg-base-100 dark:text-base-900" disabled={busy || refreshing} on:click={create}>新建外部会话</button>
			</div>
		</header>

		{#if sessions.length > 0}
			<label class="flex flex-col gap-1 text-sm text-base-500">
				选择会话
				<select value={selected} disabled={busy || refreshing} on:change={(event) => select(event.currentTarget.value)} class="rounded-lg border border-base-200 bg-transparent px-3 py-2 text-base-900 dark:border-base-800 dark:text-base-100">
					<option value="" disabled>从上游读取…</option>
					{#each sessions as session (session.id)}
						<option value={session.id}>{session.title || session.id}</option>
					{/each}
				</select>
			</label>
		{/if}

		{#if error}<p role="alert" class="rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-700 dark:text-red-300">{error}</p>{/if}

		{#if active}
			<section aria-label="上游会话历史" class="space-y-4 rounded-xl border border-base-200 p-4 dark:border-base-800">
				<h2 class="font-medium">{active.title || active.id}</h2>
				{#each active.messages as message (message.id)}
					<article class="rounded-lg bg-base-50 px-3 py-2 dark:bg-base-900">
						<div class="mb-1 text-xs font-medium text-base-500">{message.role === 'user' ? '你' : '上游回复'}</div>
						<p class="whitespace-pre-wrap break-words text-sm">{message.content}</p>
					</article>
				{:else}
					<p class="text-sm text-base-500">这条会话还没有消息。</p>
				{/each}
				{#if active.status === 'running'}<p role="status" class="text-sm text-base-500">上游正在生成…</p>{/if}
				{#if active.status === 'failed'}<p role="status" class="text-sm text-red-600">上游报告上次生成失败。</p>{/if}
			</section>

			<form class="space-y-2" on:submit|preventDefault={send}>
				<label for="external-chat-input" class="text-sm font-medium">发送新消息</label>
				<textarea id="external-chat-input" rows="3" maxlength="32768" bind:value={draft} class="block w-full rounded-xl border border-base-200 bg-transparent p-3 text-sm dark:border-base-800" placeholder="文字将发送给上游服务"></textarea>
				<button type="submit" disabled={busy || refreshing || uncertain || !draft.trim() || active.status === 'running'} class="rounded-lg bg-base-900 px-4 py-2 text-sm text-white disabled:opacity-50 dark:bg-base-100 dark:text-base-900">发送</button>
			</form>
		{:else if !busy && !error}
			<p class="rounded-xl border border-dashed border-base-200 p-6 text-sm text-base-500 dark:border-base-800">选择一条历史会话，或新建外部会话。</p>
		{/if}
	</div>
</div>
