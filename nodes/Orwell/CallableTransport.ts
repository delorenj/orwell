import http from 'node:http';
import type { IDataObject } from 'n8n-workflow';

export async function callOrwell(operation: string, timeoutSeconds: number): Promise<IDataObject> {
	if (!['state', 'in', 'out'].includes(operation)) throw new Error('Invalid Orwell operation');
	if (!Number.isInteger(timeoutSeconds) || timeoutSeconds < 1 || timeoutSeconds > 600) {
		throw new Error('Callable timeout must be an integer from 1 to 600 seconds');
	}
	// Deployment-owned only: workflows cannot choose a URL, command, credential or filesystem path.
	const portText = process.env.ORWELL_CALL_PORT ?? '';
	const token = process.env.ORWELL_CALL_TOKEN ?? '';
	if (!/^\d{4,5}$/.test(portText) || +portText < 1024 || +portText > 65535 ||
		! /^[A-Za-z0-9_-]{32,128}$/.test(token)) {
		throw new Error('Orwell callable transport is not configured');
	}
	const body = JSON.stringify({ version: 1, operation, timeoutSeconds });
	// Linux same-kernel CLOCK_MONOTONIC deadline includes the server's accept backlog.
	const budgetMs = (timeoutSeconds + 3) * 1000;
	const deadlineNs = process.hrtime.bigint() + BigInt(budgetMs) * 1_000_000n;
	return await new Promise<IDataObject>((resolve, reject) => {
		const request = http.request({
			host: '127.0.0.1', port: +portText, path: '/v1/clock', method: 'POST',
			agent: false, headers: {
				'X-Orwell-Deadline-Ns': deadlineNs.toString(),
				'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body),
				Authorization: `Bearer ${token}`,
			},
		}, (response) => {
			const chunks: Buffer[] = [];
			let size = 0;
			response.on('data', (chunk: Buffer) => {
				size += chunk.length;
				if (size > 65536) {
					request.destroy(new Error('Orwell response limit exceeded'));
				} else chunks.push(chunk);
			});
			response.on('error', () => reject(new Error('Orwell response interrupted')));
			response.on('end', () => {
				if (response.statusCode !== 200) {
					reject(new Error(`Orwell callable failed (HTTP ${response.statusCode})`));
					return;
				}
				try {
					const value = JSON.parse(Buffer.concat(chunks).toString('utf8'));
					if (value.version !== 1 || value.operation !== operation || value.success !== true ||
						!['fixture', 'native'].includes(value.provider) ||
						(operation === 'state' && (!value.state || !['clocked_in', 'clocked_out', 'unknown', 'error'].includes(value.state.derived_status)))) {
						throw new Error('Invalid response');
					}
					resolve(value as IDataObject);
				} catch {
					reject(new Error('Invalid Orwell callable response'));
				}
			});
		});
		// Absolute deadline, not the socket inactivity timeout (slow-drip bodies cannot extend it).
		const remainingMs = Number(deadlineNs - process.hrtime.bigint()) / 1_000_000;
		const deadline = setTimeout(() => request.destroy(new Error('Orwell callable deadline exceeded')), Math.max(0, remainingMs));
		request.on('close', () => clearTimeout(deadline));
		request.on('error', () => reject(new Error('Orwell callable unavailable or deadline exceeded')));
		request.end(body);
	});
}
